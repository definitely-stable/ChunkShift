#!/usr/bin/env python3
"""Deterministic, spec-accurate binary container & corpus generators for R1 (PATCH-CORPUS-001).

Generates seeded, zero-binary-in-git benchmark corpora for:
  - Vertical 1: Game Containers (Godot PCK v2, UnityFS v7 Uncompressed/LZ4/LZMA, Unreal PAK v8)
  - Vertical 3: AI Artifacts & Local Databases (SQLite+FTS5, GGUF v3, ONNX Protobuf)
  - Vertical 4: Desktop App Folder (real .NET runtime DLLs + app DLLs + UI assets + SQLite + PAK)

Requires Python 3.14+ stdlib (`sqlite3` with FTS5, `compression.zstd`, `lzma`) and
system `liblz4.so.1` for real LZ4 block compression in UnityFS ChunkBasedCompression.
"""

from __future__ import annotations

import argparse
import array
import compression.zstd as zstd
import ctypes
import hashlib
import json
import lzma
import math
import os
import random
import shutil
import sqlite3
import struct
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

GENERATOR_VERSION = 1

# Fixed deterministic seeds per vertical/domain (recorded in evidence metadata).
SEEDS = {
    "v1_game_assets_v1": 0x5231_0001_0000_0001,
    "v1_game_assets_v2": 0x5231_0001_0000_0002,
    "v2_multigb_base": 0x5231_0002_0000_0001,
    "v2_multigb_mutate": 0x5231_0002_0000_0002,
    "v3_sqlite_base": 0x5231_0003_0000_0001,
    "v3_sqlite_1pct": 0x5231_0003_0000_0002,
    "v3_sqlite_10pct": 0x5231_0003_0000_0003,
    "v3_gguf_base": 0x5231_0003_0000_0010,
    "v3_gguf_lora": 0x5231_0003_0000_0011,
    "v3_gguf_requant": 0x5231_0003_0000_0012,
    "v3_onnx_base": 0x5231_0003_0000_0020,
    "v3_onnx_head": 0x5231_0003_0000_0021,
    "v3_onnx_retrain": 0x5231_0003_0000_0022,
    "v4_desktop_base": 0x5231_0004_0000_0001,
    "v4_desktop_code": 0x5231_0004_0000_0002,
    "v4_desktop_small": 0x5231_0004_0000_0003,
    "v4_desktop_heavy": 0x5231_0004_0000_0004,
}


# ---------------------------------------------------------------------------
# Native liblz4.so.1 wrapper (LZ4 raw block format used by UnityFS)
# ---------------------------------------------------------------------------

class _Lz4Native:
    def __init__(self) -> None:
        lib = None
        for candidate in ("liblz4.so.1", "/lib/x86_64-linux-gnu/liblz4.so.1", "liblz4.so"):
            try:
                lib = ctypes.CDLL(candidate)
                break
            except OSError:
                continue
        if lib is None:
            raise RuntimeError("liblz4.so.1 not found; required for UnityFS LZ4 block compression.")
        self._lib = lib
        self._lib.LZ4_compressBound.argtypes = [ctypes.c_int]
        self._lib.LZ4_compressBound.restype = ctypes.c_int
        self._lib.LZ4_compress_default.argtypes = [
            ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_int
        ]
        self._lib.LZ4_compress_default.restype = ctypes.c_int
        self._lib.LZ4_decompress_safe.argtypes = [
            ctypes.c_char_p, ctypes.c_char_p, ctypes.c_int, ctypes.c_int
        ]
        self._lib.LZ4_decompress_safe.restype = ctypes.c_int
        self._lib.LZ4_versionNumber.argtypes = []
        self._lib.LZ4_versionNumber.restype = ctypes.c_int

    @property
    def version_number(self) -> int:
        return int(self._lib.LZ4_versionNumber())

    def compress_block(self, data: bytes) -> bytes:
        n = len(data)
        if n == 0:
            return b""
        cap = self._lib.LZ4_compressBound(n)
        dst = ctypes.create_string_buffer(cap)
        written = self._lib.LZ4_compress_default(data, dst, n, cap)
        if written <= 0:
            raise RuntimeError(f"LZ4_compress_default failed for {n} bytes (rc={written})")
        return dst.raw[:written]

    def decompress_block(self, data: bytes, uncompressed_size: int) -> bytes:
        if uncompressed_size == 0:
            return b""
        dst = ctypes.create_string_buffer(uncompressed_size)
        decoded = self._lib.LZ4_decompress_safe(data, dst, len(data), uncompressed_size)
        if decoded != uncompressed_size:
            raise RuntimeError(
                f"LZ4_decompress_safe mismatch: got {decoded}, expected {uncompressed_size}"
            )
        return dst.raw


_LZ4: _Lz4Native | None = None


def get_lz4() -> _Lz4Native:
    global _LZ4
    if _LZ4 is None:
        _LZ4 = _Lz4Native()
    return _LZ4


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# Fast deterministic realistic payload builders
# ---------------------------------------------------------------------------

def _make_dds_texture(seed: int, size: int) -> bytes:
    """Valid 128-byte DDS header + spatially correlated 16-byte BC7-like blocks (~1.35-1.5x compressible)."""
    assert size >= 256
    body_len = size - 128
    width = 1024
    height = max(4, (body_len // 16) // (width // 4) * 4)
    # DDS_HEADER (124 bytes after 4-byte magic)
    header = bytearray(128)
    header[0:4] = b"DDS "
    struct.pack_into(
        "<7I", header, 4,
        124,          # dwSize
        0x000A1007,   # dwFlags (CAPS|HEIGHT|WIDTH|PIXELFORMAT|MIPMAPCOUNT|LINEARSIZE)
        height,
        width,
        body_len,     # dwPitchOrLinearSize
        0,            # dwDepth
        1,            # dwMipMapCount
    )
    # DDS_PIXELFORMAT at offset 76 (32 bytes)
    struct.pack_into("<2I4s5I", header, 76, 32, 0x4, b"DXT5", 0, 0, 0, 0, 0)
    struct.pack_into("<2I", header, 108, 0x1000, 0)  # dwCaps = DDSCAPS_TEXTURE

    rng = random.Random(seed)
    # Build spatially correlated BC7-like blocks: 8-byte smooth endpoint palette + 8-byte index bits.
    # Every 4 KiB tile uses a distinct local palette so no two 64 KiB chunks repeat, while
    # preserving realistic ~1.4x-1.6x compressibility.
    out = bytearray(size)
    out[0:128] = header
    pos = 128
    tile_idx = 0
    while pos < size:
        tile_len = min(4096, size - pos)
        # 16 unique 16-byte block templates per 4 KiB tile (256 blocks per tile -> local repetition)
        palette = [rng.randbytes(16) for _ in range(16)]
        # Deterministic local pattern with slight per-block index variation
        idx_bytes = rng.randbytes((tile_len + 15) // 16)
        tile = bytearray()
        for b_i, sel in enumerate(idx_bytes):
            blk = bytearray(palette[sel & 0x0F])
            # Perturb the last 4 index bytes slightly so blocks aren't trivial copies
            blk[12] ^= (b_i + tile_idx) & 0xFF
            blk[13] ^= ((sel >> 4) + tile_idx) & 0xFF
            tile.extend(blk)
        out[pos:pos + tile_len] = tile[:tile_len]
        pos += tile_len
        tile_idx += 1
    return bytes(out)


def _make_mesh_buffer(seed: int, size: int) -> bytes:
    """Structured 32-byte vertex records + uint32 triangle index strips (~1.8-2.2x compressible)."""
    assert size >= 256
    rng = random.Random(seed)
    body_len = size - 16
    vert_bytes = (body_len * 2 // 3) & ~31
    idx_bytes = (body_len - vert_bytes) & ~3
    vert_count = vert_bytes // 32
    idx_count = idx_bytes // 4

    out = bytearray(size)
    struct.pack_into("<4sIII", out, 0, b"MESH", 1, vert_count, idx_count)

    # Vertices: 8 float32/uint32 fields per vertex with structured quantized coordinates
    verts = array.array("f")
    base_x = rng.uniform(-50.0, 50.0)
    base_y = rng.uniform(-50.0, 50.0)
    base_z = rng.uniform(-50.0, 50.0)
    stride_f = 0.015625
    # Build in 256-vertex strips for speed + spatial coherence
    for s in range(0, vert_count, 256):
        n = min(256, vert_count - s)
        sx = base_x + (s & 0xFF) * stride_f + rng.uniform(-0.25, 0.25)
        sy = base_y + (s >> 8) * stride_f
        nx = rng.choice((-1.0, 0.0, 0.5, 0.70710677, 1.0))
        ny = rng.choice((0.0, 0.5, 0.70710677, 1.0))
        nz = 0.0
        for i in range(n):
            u = (i & 31) * 0.03125
            v = (i >> 5) * 0.125
            verts.extend((sx + u, sy + v, base_z, nx, ny, nz, u, v))
    vb = verts.tobytes()
    out[16:16 + len(vb)] = vb

    # Triangle strip indices (monotonic with local reuse)
    indices = array.array("I")
    max_v = max(1, vert_count - 4)
    for t in range(idx_count // 3):
        b = (t * 2) % max_v
        indices.extend((b, b + 1, b + 2))
    while len(indices) < idx_count:
        indices.append(0)
    ib = indices.tobytes()
    out[16 + vert_bytes:16 + vert_bytes + len(ib)] = ib
    return bytes(out)


def _make_wav_audio(seed: int, size: int) -> bytes:
    """Valid 44-byte RIFF/WAVE header + 16-bit 44.1 kHz stereo multi-harmonic PCM (~1.35-1.55x compressible)."""
    assert size >= 128
    data_len = (size - 44) & ~3
    out = bytearray(size)
    # RIFF/WAVE PCM header
    struct.pack_into(
        "<4sI4s4sIHHIIHH4sI",
        out,
        0,
        b"RIFF",
        36 + data_len,
        b"WAVE",
        b"fmt ",
        16,          # PCM chunk size
        1,           # PCM format
        2,           # stereo
        44100,       # sample rate
        44100 * 4,   # byte rate
        4,           # block align
        16,          # bits per sample
        b"data",
        data_len,
    )
    rng = random.Random(seed)
    # Precompute a 4096-sample harmonic wavetable per audio asset
    f1 = rng.uniform(110.0, 440.0)
    f2 = f1 * rng.uniform(1.49, 2.01)
    f3 = f1 * rng.uniform(2.98, 3.51)
    phase = rng.uniform(0.0, math.tau)
    table = [
        int(
            18000.0 * math.sin(math.tau * f1 * i / 44100.0 + phase)
            + 7000.0 * math.sin(math.tau * f2 * i / 44100.0)
            + 3000.0 * math.sin(math.tau * f3 * i / 44100.0)
        )
        for i in range(4096)
    ]
    n_samples = data_len // 2
    samples = array.array("h", [0]) * n_samples
    # Fill in 4096-sample frames with varying gain + deterministic low-bit dither
    dither_raw = rng.randbytes(n_samples)
    for base in range(0, n_samples, 4096):
        end = min(base + 4096, n_samples)
        gain_num = 160 + ((base // 4096 * 37 + (seed & 0x3F)) % 96)
        shift = (base // 4096 * 13) & 4095
        for j in range(end - base):
            val = (table[(j + shift) & 4095] * gain_num) >> 8
            val += (dither_raw[base + j] & 0x3F) - 32
            if val > 32767:
                val = 32767
            elif val < -32768:
                val = -32768
            samples[base + j] = val
    sb = samples.tobytes()
    out[44:44 + len(sb)] = sb
    return bytes(out)


def _make_ogg_media(seed: int, size: int) -> bytes:
    """OggS-framed high-entropy pre-compressed media stream (~1.00x incompressible)."""
    rng = random.Random(seed)
    out = bytearray(rng.randbytes(size))
    # Stamp valid OggS capture pattern headers every 64 KiB
    page_seq = 0
    for off in range(0, size - 28, 65536):
        struct.pack_into("<4sBBqIIIB", out, off, b"OggS", 0, 0x02 if off == 0 else 0x00, page_seq * 4096, seed & 0xFFFFFFFF, page_seq, 0, 1)
        page_seq += 1
    return bytes(out)


def _make_level_scene(seed: int, size: int, revision: int = 1) -> bytes:
    """Structured JSON entity scene table (~4.5x compressible)."""
    rng = random.Random(seed)
    prefabs = ("wall_stone", "pillar_marble", "crate_wood", "torch_lit", "npc_guard", "trigger_zone", "foliage_oak")
    parts = [f'{{"scene_version":{revision},"seed":{seed},"entities":[']
    cur = len(parts[0])
    eid = 0
    while cur < size - 160:
        px = round(rng.uniform(-512.0, 512.0), 3)
        py = round(rng.uniform(-64.0, 128.0), 3)
        pz = round(rng.uniform(-512.0, 512.0), 3)
        ry = round(rng.uniform(0.0, 360.0), 2)
        pf = prefabs[rng.randrange(len(prefabs))]
        sep = "," if eid > 0 else ""
        rec = f'{sep}{{"id":{eid},"p":"{pf}","t":[{px},{py},{pz}],"r":{ry},"hp":{100 + (eid % 50)},"f":{eid & 7}}}'
        parts.append(rec)
        cur += len(rec)
        eid += 1
    parts.append("]}")
    raw = "".join(parts).encode("utf-8")
    if len(raw) < size:
        raw += b" " * (size - len(raw))
    return raw[:size]


def _make_script(seed: int, size: int, revision: int = 1) -> bytes:
    """Deterministic UTF-8 gameplay script (~4x compressible)."""
    rng = random.Random(seed)
    lines = [f"# ChunkShift R1 synthetic gameplay script rev={revision} seed={seed}\n"]
    cur = len(lines[0])
    fn_idx = 0
    while cur < size - 120:
        a = rng.randint(1, 999)
        b = rng.randint(1, 999)
        c = round(rng.uniform(0.1, 9.9), 3)
        block = (
            f"func action_{fn_idx:04d}(state: Dictionary, dt: float) -> float:\n"
            f"\tvar score := float(state.get('k_{a}', {b})) * {c} + dt\n"
            f"\treturn clamp(score, 0.0, {a + b}.0)\n\n"
        )
        lines.append(block)
        cur += len(block)
        fn_idx += 1
    raw = "".join(lines).encode("utf-8")
    if len(raw) < size:
        raw += b"\n" * (size - len(raw))
    return raw[:size]


# ---------------------------------------------------------------------------
# Vertical 1: Shared 64.0 MiB Logical Game Asset Set + Canonical 4.08% Mutation
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class LogicalAsset:
    path: str
    data: bytes


def build_game_assets(scale_mib: int = 64, variant: str = "v1") -> list[LogicalAsset]:
    """Build the canonical 48-asset logical game payload (64.0 MiB at scale_mib=64).

    `scale_mib` must divide 64 cleanly (e.g. 64 for benchmark, 4 for compact decode.py mirror).
    `variant` is "v1" or "v2" (canonical 4.08% logical edit across all V1 containers).
    """
    if scale_mib not in (4, 8, 16, 32, 64):
        raise ValueError(f"Unsupported scale_mib={scale_mib}; expected one of 4,8,16,32,64")
    div = 64 // scale_mib
    base_seed = SEEDS["v1_game_assets_v1"]
    mut_seed = SEEDS["v1_game_assets_v2"]

    assets: dict[str, bytes] = {}
    for i in range(12):
        assets[f"textures/tex_{i:02d}.dds"] = _make_dds_texture(base_seed + 100 + i, (2 * 1024 * 1024) // div)
    for i in range(10):
        assets[f"meshes/mesh_{i:02d}.mesh"] = _make_mesh_buffer(base_seed + 200 + i, (1536 * 1024) // div)
    for i in range(6):
        assets[f"audio/sfx_{i:02d}.wav"] = _make_wav_audio(base_seed + 300 + i, (2 * 1024 * 1024) // div)
    for i in range(6):
        assets[f"media/clip_{i:02d}.ogg"] = _make_ogg_media(base_seed + 400 + i, (1536 * 1024) // div)
    for i in range(6):
        assets[f"levels/lvl_{i:02d}.scn"] = _make_level_scene(base_seed + 500 + i, (512 * 1024) // div, revision=1)
    for i in range(8):
        assets[f"scripts/scr_{i:02d}.gd"] = _make_script(base_seed + 600 + i, (128 * 1024) // div, revision=1)

    if variant == "v2":
        # 1. Edit 3 scripts (scr_00 grows by +4 KiB/div, scr_02 & scr_05 edited in-place)
        s0 = bytearray(assets["scripts/scr_00.gd"])
        patch_len = max(512, 8192 // div)
        grow_len = max(256, 4096 // div)
        s0[-patch_len:] = _make_script(mut_seed + 1, patch_len, revision=2)
        s0.extend(_make_script(mut_seed + 2, grow_len, revision=2))
        assets["scripts/scr_00.gd"] = bytes(s0)

        for k, idx in (("scripts/scr_02.gd", 3), ("scripts/scr_05.gd", 4)):
            sb = bytearray(assets[k])
            mid = len(sb) // 2
            sb[mid:mid + patch_len] = _make_script(mut_seed + idx, patch_len, revision=2)
            assets[k] = bytes(sb)

        # 2. Mutate ~15% + grow +8 KiB/div in levels/lvl_02.scn
        lvl = bytearray(assets["levels/lvl_02.scn"])
        mut_span = max(1024, (len(lvl) * 15) // 100)
        lvl_grow = max(512, 8192 // div)
        off = len(lvl) // 3
        lvl[off:off + mut_span] = _make_level_scene(mut_seed + 10, mut_span, revision=2)
        lvl.extend(_make_level_scene(mut_seed + 11, lvl_grow, revision=2))
        assets["levels/lvl_02.scn"] = bytes(lvl)

        # 3. Replace 1 full texture (textures/tex_04.dds)
        assets["textures/tex_04.dds"] = _make_dds_texture(mut_seed + 20, (2 * 1024 * 1024) // div)

        # 4. Add 1 brand-new DLC texture (512 KiB/div)
        assets["textures/tex_12_dlc.dds"] = _make_dds_texture(mut_seed + 30, (512 * 1024) // div)
    elif variant != "v1":
        raise ValueError(f"Unknown variant={variant}")

    return [LogicalAsset(p, assets[p]) for p in sorted(assets.keys())]


# --- 1A. Godot PCK v2 ---

def _align_up(value: int, alignment: int) -> int:
    return (value + alignment - 1) & ~(alignment - 1)


def write_godot_pck(path: Path, assets: list[LogicalAsset], *, alignment: int = 32, stable_append_order: bool = False) -> dict[str, object]:
    """Write a spec-accurate Godot 4.x PCK v2 container (`GDPC`, version 2)."""
    ordered = list(assets)
    if stable_append_order:
        # Keep immutable media/textures/meshes/audio first, volatile levels/scripts/dlc at the end
        def _rank(a: LogicalAsset) -> tuple[int, str]:
            if a.path.endswith("_dlc.dds"):
                return (3, a.path)
            if a.path.startswith(("scripts/", "levels/")):
                return (2, a.path)
            return (1, a.path)
        ordered.sort(key=_rank)

    # First pass: compute directory size to determine file_base
    dir_entries = []
    dir_size = 4  # uint32 file_count
    rel_offset = 0
    for asset in ordered:
        res_path = f"res://{asset.path}".encode("utf-8")
        pad = (-len(res_path)) % 4
        padded_path = res_path + (b"\x00" * pad)
        md5_digest = hashlib.md5(asset.data).digest()
        dir_entries.append((padded_path, rel_offset, len(asset.data), md5_digest, asset.data))
        dir_size += 4 + len(padded_path) + 8 + 8 + 16 + 4
        rel_offset = _align_up(rel_offset + len(asset.data), alignment)

    header_size = 96
    file_base = _align_up(header_size + dir_size, alignment)

    with path.open("wb") as f:
        # 96-byte PCK v2 header
        f.write(b"GDPC")
        f.write(struct.pack("<IIIIIQ", 2, 4, 3, 0, 0, file_base))
        f.write(b"\x00" * 64)
        # Directory table
        f.write(struct.pack("<I", len(dir_entries)))
        for padded_path, ofs, size, md5_digest, _ in dir_entries:
            f.write(struct.pack("<I", len(padded_path)))
            f.write(padded_path)
            f.write(struct.pack("<QQ16sI", ofs, size, md5_digest, 0))
        # Pad to file_base
        cur = f.tell()
        if cur < file_base:
            f.write(b"\x00" * (file_base - cur))
        # Asset payloads
        for _, ofs, size, _, payload in dir_entries:
            target_pos = file_base + ofs
            cur = f.tell()
            if cur < target_pos:
                f.write(b"\x00" * (target_pos - cur))
            f.write(payload)
        # Final alignment pad
        final_pos = _align_up(f.tell(), alignment)
        if final_pos > f.tell():
            f.write(b"\x00" * (final_pos - f.tell()))

    return {"format": "godot-pck-v2", "fileCount": len(dir_entries), "alignment": alignment, "fileBase": file_base}


def validate_godot_pck(path: Path) -> dict[str, object]:
    raw = path.read_bytes()
    if raw[0:4] != b"GDPC":
        raise ValueError("Invalid Godot PCK magic")
    fmt_ver, vmaj, vmin, vpat, flags, file_base = struct.unpack_from("<IIIIIQ", raw, 4)
    if fmt_ver != 2:
        raise ValueError(f"Expected PCK v2, got {fmt_ver}")
    pos = 96
    (file_count,) = struct.unpack_from("<I", raw, pos)
    pos += 4
    total_payload = 0
    for _ in range(file_count):
        (path_len,) = struct.unpack_from("<I", raw, pos)
        pos += 4
        pos += path_len
        ofs, size, md5_stored, eflags = struct.unpack_from("<QQ16sI", raw, pos)
        pos += 36
        payload = raw[file_base + ofs:file_base + ofs + size]
        if len(payload) != size:
            raise ValueError("Truncated PCK asset payload")
        if hashlib.md5(payload).digest() != md5_stored:
            raise ValueError("PCK asset MD5 mismatch")
        total_payload += size
    return {"magic": "GDPC", "version": fmt_ver, "engine": f"{vmaj}.{vmin}.{vpat}", "files": file_count, "payloadBytes": total_payload}


# --- 1B. UnityFS v7 (Uncompressed, LZ4 ChunkBasedCompression, LZMA Solid) ---

def _build_unity_cab_stream(assets: list[LogicalAsset], *, entry_alignment: int = 16, stable_first: bool = False) -> tuple[bytes, str]:
    """Assemble a CAB serialized asset stream containing all logical assets."""
    ordered = list(assets)
    if stable_first:
        def _rank(a: LogicalAsset) -> tuple[int, str]:
            if a.path.endswith("_dlc.dds"):
                return (3, a.path)
            if a.path.startswith(("scripts/", "levels/")):
                return (2, a.path)
            return (1, a.path)
        ordered.sort(key=_rank)

    # Compact CAB header + object directory (placed at the end in stable_first mode so
    # growing directory entries never shift block-0 asset offsets!).
    toc_entries = []
    buf = bytearray()
    if not stable_first:
        # Standard CAB: small 64-byte header at offset 0, contiguous assets with 16-byte align
        buf.extend(b"UNITYCAB")
        buf.extend(struct.pack(">QQ", 22, len(ordered)))
        buf.extend(b"\x00" * (64 - len(buf)))
        for asset in ordered:
            pad = (-len(buf)) % entry_alignment
            if pad:
                buf.extend(b"\x00" * pad)
            ofs = len(buf)
            buf.extend(asset.data)
            toc_entries.append((asset.path, ofs, len(asset.data)))
        toc_blob = json.dumps(toc_entries, separators=(",", ":")).encode("utf-8")
        buf.extend(struct.pack(">I", len(toc_blob)))
        buf.extend(toc_blob)
    else:
        # Block-aligned CAB: every asset starts on an exact `entry_alignment` (128 KiB) boundary,
        # and the CAB TOC footer is appended at the very end on its own 128 KiB block!
        for asset in ordered:
            pad = (-len(buf)) % entry_alignment
            if pad:
                buf.extend(b"\x00" * pad)
            ofs = len(buf)
            buf.extend(asset.data)
            toc_entries.append((asset.path, ofs, len(asset.data)))
        pad = (-len(buf)) % entry_alignment
        if pad:
            buf.extend(b"\x00" * pad)
        toc_blob = json.dumps(toc_entries, separators=(",", ":")).encode("utf-8")
        buf.extend(b"UNITYCAB")
        buf.extend(struct.pack(">QI", len(ordered), len(toc_blob)))
        buf.extend(toc_blob)

    cab_bytes = bytes(buf)
    cab_name = "CAB-" + hashlib.md5(ordered[0].path.encode("utf-8")).hexdigest()
    return cab_bytes, cab_name


def write_unityfs(
    path: Path,
    assets: list[LogicalAsset],
    *,
    mode: str,  # "uncompressed" | "lz4-shifted" | "lz4-aligned" | "lzma-solid"
    lz4_block_size: int = 131072,
) -> dict[str, object]:
    """Write a spec-accurate UnityFS v7 AssetBundle in Uncompressed, LZ4, or LZMA mode."""
    if mode == "lz4-aligned":
        cab_bytes, cab_name = _build_unity_cab_stream(assets, entry_alignment=lz4_block_size, stable_first=True)
    else:
        cab_bytes, cab_name = _build_unity_cab_stream(assets, entry_alignment=16, stable_first=False)

    cab_md5 = hashlib.md5(cab_bytes).digest()
    blocks_meta: list[tuple[int, int, int]] = []
    compressed_chunks: list[bytes] = []

    if mode == "uncompressed":
        flags = 0x40  # BlocksAndDirectoryInfoCombined, blocksInfo compression = None (0)
        blocks_meta.append((len(cab_bytes), len(cab_bytes), 0x0040))
        compressed_chunks.append(cab_bytes)
    elif mode in ("lz4-shifted", "lz4-aligned"):
        flags = 0x42  # BlocksAndDirectoryInfoCombined, blocksInfo compression = LZ4 (2)
        lz4 = get_lz4()
        for off in range(0, len(cab_bytes), lz4_block_size):
            raw_blk = cab_bytes[off:off + lz4_block_size]
            comp_blk = lz4.compress_block(raw_blk)
            if len(comp_blk) < len(raw_blk):
                blocks_meta.append((len(raw_blk), len(comp_blk), 0x0042))
                compressed_chunks.append(comp_blk)
            else:
                # Unity stores incompressible blocks raw (compression type 0)
                blocks_meta.append((len(raw_blk), len(raw_blk), 0x0040))
                compressed_chunks.append(raw_blk)
    elif mode == "lzma-solid":
        flags = 0x41  # BlocksAndDirectoryInfoCombined, blocksInfo compression = LZMA (1)
        # UnityFS LZMA uses LZMA1 FORMAT_ALONE (5-byte props + 8-byte size + stream).
        # Use preset=3 so 64 MiB compresses in ~4-5s while being a true solid LZMA1 stream.
        comp_all = lzma.compress(cab_bytes, format=lzma.FORMAT_ALONE, preset=3)
        blocks_meta.append((len(cab_bytes), len(comp_all), 0x0041))
        compressed_chunks.append(comp_all)
    else:
        raise ValueError(f"Unknown UnityFS mode={mode}")

    # Build uncompressed blocksInfo (big-endian)
    bi = bytearray()
    bi.extend(cab_md5)
    bi.extend(struct.pack(">i", len(blocks_meta)))
    for uncomp_sz, comp_sz, blk_flags in blocks_meta:
        bi.extend(struct.pack(">IIH", uncomp_sz, comp_sz, blk_flags))
    # 1 directory node for the CAB stream
    bi.extend(struct.pack(">i", 1))
    bi.extend(struct.pack(">qqI", 0, len(cab_bytes), 4))
    bi.extend(cab_name.encode("utf-8") + b"\x00")
    bi_uncomp = bytes(bi)

    bi_comp_type = flags & 0x3F
    if bi_comp_type == 0:
        bi_comp = bi_uncomp
    elif bi_comp_type == 2:
        bi_comp = get_lz4().compress_block(bi_uncomp)
    elif bi_comp_type == 1:
        bi_comp = lzma.compress(bi_uncomp, format=lzma.FORMAT_ALONE, preset=3)
    else:
        raise ValueError(f"Unsupported blocksInfo compression type {bi_comp_type}")

    # Header prefix (strings + version + 20-byte tail)
    prefix = b"UnityFS\x00" + struct.pack(">I", 7) + b"5.x.x\x00" + b"2022.3.40f1\x00"
    header_len = len(prefix) + 20
    header_pad = (-header_len) % 16  # UnityFS v7 aligns blocksInfo to 16 bytes
    data_len = sum(len(c) for c in compressed_chunks)
    total_size = header_len + header_pad + len(bi_comp) + data_len

    with path.open("wb") as f:
        f.write(prefix)
        f.write(struct.pack(">qIII", total_size, len(bi_comp), len(bi_uncomp), flags))
        if header_pad:
            f.write(b"\x00" * header_pad)
        f.write(bi_comp)
        for chunk in compressed_chunks:
            f.write(chunk)

    return {
        "format": f"unityfs-v7-{mode}",
        "flags": hex(flags),
        "blockCount": len(blocks_meta),
        "uncompressedCabBytes": len(cab_bytes),
        "fileBytes": total_size,
    }


def validate_unityfs(path: Path) -> dict[str, object]:
    raw = path.read_bytes()
    pos = 0
    def read_cstr() -> bytes:
        nonlocal pos
        end = raw.index(b"\x00", pos)
        val = raw[pos:end]
        pos = end + 1
        return val

    sig = read_cstr()
    if sig != b"UnityFS":
        raise ValueError(f"Invalid UnityFS signature: {sig!r}")
    (version,) = struct.unpack_from(">I", raw, pos)
    pos += 4
    if version != 7:
        raise ValueError(f"Expected UnityFS v7, got {version}")
    _u_ver = read_cstr()
    _u_rev = read_cstr()
    total_size, comp_bi_sz, uncomp_bi_sz, flags = struct.unpack_from(">qIII", raw, pos)
    pos += 20
    if total_size != len(raw):
        raise ValueError(f"UnityFS size mismatch: header={total_size} actual={len(raw)}")
    pos = _align_up(pos, 16)
    bi_comp = raw[pos:pos + comp_bi_sz]
    pos += comp_bi_sz

    bi_comp_type = flags & 0x3F
    if bi_comp_type == 0:
        bi = bi_comp
    elif bi_comp_type in (2, 3):
        bi = get_lz4().decompress_block(bi_comp, uncomp_bi_sz)
    elif bi_comp_type == 1:
        bi = lzma.decompress(bi_comp, format=lzma.FORMAT_ALONE)
    else:
        raise ValueError(f"Unknown blocksInfo comp type {bi_comp_type}")
    if len(bi) != uncomp_bi_sz:
        raise ValueError("blocksInfo length mismatch")

    bpos = 0
    md5_stored = bi[bpos:bpos + 16]
    bpos += 16
    (blk_count,) = struct.unpack_from(">i", bi, bpos)
    bpos += 4
    blocks = []
    for _ in range(blk_count):
        blocks.append(struct.unpack_from(">IIH", bi, bpos))
        bpos += 10
    (node_count,) = struct.unpack_from(">i", bi, bpos)
    bpos += 4

    # Decompress every storage block and verify CAB MD5
    md5_calc = hashlib.md5()
    total_uncomp = 0
    lz4 = get_lz4()
    for uncomp_sz, comp_sz, blk_flags in blocks:
        blk_raw = raw[pos:pos + comp_sz]
        pos += comp_sz
        ctype = blk_flags & 0x3F
        if ctype == 0:
            dec = blk_raw
        elif ctype in (2, 3):
            dec = lz4.decompress_block(blk_raw, uncomp_sz)
        elif ctype == 1:
            dec = lzma.decompress(blk_raw, format=lzma.FORMAT_ALONE)
        else:
            raise ValueError(f"Unknown block compression {ctype}")
        if len(dec) != uncomp_sz:
            raise ValueError("Block decompressed size mismatch")
        md5_calc.update(dec)
        total_uncomp += uncomp_sz

    if pos != len(raw):
        raise ValueError(f"Trailing bytes in UnityFS: pos={pos}, len={len(raw)}")
    if md5_calc.digest() != md5_stored:
        raise ValueError("UnityFS CAB MD5 mismatch")
    return {
        "signature": "UnityFS",
        "version": version,
        "flags": hex(flags),
        "blocks": blk_count,
        "nodes": node_count,
        "uncompressedCabBytes": total_uncomp,
    }


# --- 1C. Unreal / Classic Unencrypted `.pak` v8 ---

UNREAL_PAK_MAGIC = 0x5A6F12E1


def write_unreal_pak(
    path: Path,
    assets: list[LogicalAsset],
    *,
    per_asset_zstd: bool = False,
    sector_align: int = 4096,
    block_size: int = 65536,
) -> dict[str, object]:
    """Write a spec-accurate unencrypted Unreal-style `.pak` v8 archive + footer TOC."""
    toc_entries = []
    comp_method = 1 if per_asset_zstd else 0

    with path.open("wb") as f:
        for asset in assets:
            cur = f.tell()
            aligned = _align_up(cur, sector_align)
            if aligned > cur:
                f.write(b"\x00" * (aligned - cur))
            entry_offset = f.tell()
            raw_data = asset.data
            sha1_20 = hashlib.sha1(raw_data).digest()

            if not per_asset_zstd:
                payload = raw_data
                comp_sz = len(payload)
                blk_sz = 0
            else:
                # Independent per-asset 64 KiB zstd blocks (like Unreal per-asset Oodle/Zstd)
                blocks_comp = []
                for off in range(0, len(raw_data), block_size):
                    blocks_comp.append(zstd.compress(raw_data[off:off + block_size], level=3))
                buf = bytearray()
                buf.extend(struct.pack("<I", len(blocks_comp)))
                for bc in blocks_comp:
                    buf.extend(struct.pack("<I", len(bc)))
                for bc in blocks_comp:
                    buf.extend(bc)
                payload = bytes(buf)
                comp_sz = len(payload)
                blk_sz = block_size

            # 53-byte local FPakEntry header
            f.write(struct.pack("<QQQI20sBI", 0, comp_sz, len(raw_data), comp_method, sha1_20, 0, blk_sz))
            f.write(payload)
            toc_entries.append((asset.path, entry_offset, comp_sz, len(raw_data), comp_method, sha1_20, blk_sz))

        # Align Index TOC to sector
        cur = f.tell()
        index_offset = _align_up(cur, sector_align)
        if index_offset > cur:
            f.write(b"\x00" * (index_offset - cur))

        # Build Index TOC
        idx = bytearray()
        mount = b"../../../Game/Content/\x00"
        idx.extend(struct.pack("<I", len(mount)))
        idx.extend(mount)
        idx.extend(struct.pack("<I", len(toc_entries)))
        for apath, eofs, csz, usz, cmeth, sha1_20, bsz in toc_entries:
            pb = apath.encode("utf-8") + b"\x00"
            idx.extend(struct.pack("<I", len(pb)))
            idx.extend(pb)
            idx.extend(struct.pack("<QQQI20sBI", eofs, csz, usz, cmeth, sha1_20, 0, bsz))

        index_bytes = bytes(idx)
        index_hash = hashlib.sha1(index_bytes).digest()
        f.write(index_bytes)

        # 61-byte FPakInfo v8 footer
        f.write(b"\x00" * 16)  # zero encryption key GUID (unencrypted)
        f.write(struct.pack("<BIIQQ20s", 0, UNREAL_PAK_MAGIC, 8, index_offset, len(index_bytes), index_hash))

    return {
        "format": "unreal-pak-v8-zstd" if per_asset_zstd else "unreal-pak-v8-raw",
        "entries": len(toc_entries),
        "indexOffset": index_offset,
        "indexSize": len(index_bytes),
    }


def validate_unreal_pak(path: Path) -> dict[str, object]:
    raw = path.read_bytes()
    if len(raw) < 61:
        raise ValueError("PAK file too short")
    enc_guid = raw[-61:-45]
    enc_idx, magic, version, idx_off, idx_sz, idx_hash = struct.unpack_from("<BIIQQ20s", raw, len(raw) - 45)
    if enc_guid != b"\x00" * 16 or enc_idx != 0:
        raise ValueError("Expected unencrypted PAK")
    if magic != UNREAL_PAK_MAGIC or version != 8:
        raise ValueError(f"Invalid PAK magic/version: {hex(magic)} v{version}")
    idx_bytes = raw[idx_off:idx_off + idx_sz]
    if hashlib.sha1(idx_bytes).digest() != idx_hash:
        raise ValueError("PAK IndexHash SHA-1 mismatch")

    pos = 0
    (mlen,) = struct.unpack_from("<I", idx_bytes, pos)
    pos += 4 + mlen
    (count,) = struct.unpack_from("<I", idx_bytes, pos)
    pos += 4
    total_uncomp = 0
    for _ in range(count):
        (plen,) = struct.unpack_from("<I", idx_bytes, pos)
        pos += 4 + plen
        eofs, csz, usz, cmeth, sha1_20, _flags, _bsz = struct.unpack_from("<QQQI20sBI", idx_bytes, pos)
        pos += 53
        payload = raw[eofs + 53:eofs + 53 + csz]
        if cmeth == 0:
            uncomp = payload
        elif cmeth == 1:
            (bcount,) = struct.unpack_from("<I", payload, 0)
            sizes = struct.unpack_from(f"<{bcount}I", payload, 4)
            ppos = 4 + 4 * bcount
            parts = []
            for s in sizes:
                parts.append(zstd.decompress(payload[ppos:ppos + s]))
                ppos += s
            uncomp = b"".join(parts)
        else:
            raise ValueError(f"Unknown PAK compression method {cmeth}")
        if len(uncomp) != usz or hashlib.sha1(uncomp).digest() != sha1_20:
            raise ValueError("PAK entry SHA-1/size mismatch")
        total_uncomp += usz
    return {"magic": hex(magic), "version": version, "entries": count, "uncompressedBytes": total_uncomp}


# ---------------------------------------------------------------------------
# Vertical 3A: Real SQLite Catalog + FTS5 Database (~64 MiB)
# ---------------------------------------------------------------------------

_VOCAB = [
    f"{root}{suffix}"
    for root in (
        "alpha", "beta", "gamma", "delta", "vector", "matrix", "shader", "kernel",
        "module", "engine", "render", "audio", "mesh", "texture", "index", "cache",
        "stream", "buffer", "packet", "signal", "sensor", "widget", "canvas", "layout",
        "dialog", "window", "theme", "plugin", "driver", "socket", "router", "broker",
        "ledger", "schema", "record", "cursor", "parser", "linker", "loader", "runner",
        "worker", "client", "server", "studio", "editor", "viewer", "search", "filter",
        "export", "import", "backup", "verify", "digest", "commit", "branch", "deploy",
        "metric", "report", "sample", "corpus", "weight", "tensor", "prompt", "tokens",
    )
    for suffix in ("", "s", "ed", "ing", "er", "al", "ic", "ix", "on", "or", "2", "x", "pro", "v2", "core", "kit")
]  # 1024 deterministic domain words

_CATEGORIES = ("electronics", "audio", "graphics", "devtools", "storage", "networking", "robotics", "datasets")


def _make_sqlite_row(rng: random.Random, row_id: int, rev: int = 1) -> tuple:
    cat = _CATEGORIES[row_id % len(_CATEGORIES)]
    sku = f"SKU-{cat[:3].upper()}-{row_id:07d}"
    title_words = [_VOCAB[rng.randrange(len(_VOCAB))] for _ in range(6)]
    title = f"{' '.join(title_words)} rev{rev} #{row_id}"
    body_words = [_VOCAB[rng.randrange(len(_VOCAB))] for _ in range(115)]
    body = " ".join(body_words)
    tags = ",".join(_VOCAB[rng.randrange(len(_VOCAB))] for _ in range(6))
    price_cents = 499 + rng.randrange(99500)
    updated_at = 1735689600 + row_id * 17 + rev * 86400
    meta = json.dumps(
        {
            "rev": rev,
            "tier": row_id % 5,
            "weight_g": 120 + (row_id % 800),
            "checksum": f"{rng.getrandbits(64):016x}",
            "flags": [row_id & 1, (row_id >> 1) & 1, (row_id >> 2) & 1],
        },
        separators=(",", ":"),
    )
    return (row_id, sku, cat, title, body, tags, price_cents, updated_at, meta)


def create_sqlite_catalog(path: Path, *, row_count: int = 29000, seed: int = SEEDS["v3_sqlite_base"]) -> dict[str, object]:
    """Create a real SQLite 3 database with 4 KiB pages + synchronized FTS5 virtual table (~64 MiB at 34k rows)."""
    if path.exists():
        path.unlink()
    conn = sqlite3.connect(str(path))
    try:
        conn.execute("PRAGMA page_size = 4096;")
        conn.execute("PRAGMA auto_vacuum = NONE;")
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = OFF;")
        conn.executescript(
            """
            CREATE TABLE items (
                id INTEGER PRIMARY KEY,
                sku TEXT NOT NULL UNIQUE,
                category TEXT NOT NULL,
                title TEXT NOT NULL,
                body TEXT NOT NULL,
                tags TEXT NOT NULL,
                price_cents INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                metadata_json TEXT NOT NULL
            );
            CREATE INDEX idx_items_category_updated ON items(category, updated_at);
            CREATE VIRTUAL TABLE items_fts USING fts5(
                title, body, tags,
                content='items', content_rowid='id',
                tokenize='unicode61'
            );
            CREATE TRIGGER items_ai AFTER INSERT ON items BEGIN
                INSERT INTO items_fts(rowid, title, body, tags)
                VALUES (new.id, new.title, new.body, new.tags);
            END;
            CREATE TRIGGER items_ad AFTER DELETE ON items BEGIN
                INSERT INTO items_fts(items_fts, rowid, title, body, tags)
                VALUES ('delete', old.id, old.title, old.body, old.tags);
            END;
            CREATE TRIGGER items_au AFTER UPDATE ON items BEGIN
                INSERT INTO items_fts(items_fts, rowid, title, body, tags)
                VALUES ('delete', old.id, old.title, old.body, old.tags);
                INSERT INTO items_fts(rowid, title, body, tags)
                VALUES (new.id, new.title, new.body, new.tags);
            END;
            """
        )
        rng = random.Random(seed)
        batch = []
        with conn:
            for row_id in range(1, row_count + 1):
                batch.append(_make_sqlite_row(rng, row_id, rev=1))
                if len(batch) >= 2000:
                    conn.executemany(
                        "INSERT INTO items(id,sku,category,title,body,tags,price_cents,updated_at,metadata_json) "
                        "VALUES (?,?,?,?,?,?,?,?,?)",
                        batch,
                    )
                    batch.clear()
            if batch:
                conn.executemany(
                    "INSERT INTO items(id,sku,category,title,body,tags,price_cents,updated_at,metadata_json) "
                    "VALUES (?,?,?,?,?,?,?,?,?)",
                    batch,
                )
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        conn.execute("PRAGMA journal_mode = DELETE;")
    finally:
        conn.close()
    # Ensure no stray sidecars
    for suffix in ("-wal", "-shm"):
        side = Path(str(path) + suffix)
        if side.exists():
            side.unlink()
    return {"rows": row_count, "bytes": path.stat().st_size}


def mutate_sqlite_catalog(
    base_path: Path,
    target_path: Path,
    *,
    churn_pct: float,
    seed: int,
    run_vacuum: bool = False,
) -> dict[str, object]:
    """Apply real SQL UPDATE+INSERT transactions (+ optional VACUUM) to a copy of base_path."""
    shutil.copy2(base_path, target_path)
    conn = sqlite3.connect(str(target_path))
    try:
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        (total_rows,) = conn.execute("SELECT count(*) FROM items;").fetchone()
        (max_id,) = conn.execute("SELECT max(id) FROM items;").fetchone()
        total_churn = max(1, int(round(total_rows * churn_pct / 100.0)))
        n_updates = max(1, int(round(total_churn * 0.78)))
        n_inserts = max(1, total_churn - n_updates)

        rng = random.Random(seed)
        update_ids = sorted(rng.sample(range(1, total_rows + 1), min(n_updates, total_rows)))
        with conn:
            for uid in update_ids:
                _, _, _, title, body, tags, price, upd, meta = _make_sqlite_row(rng, uid, rev=2)
                conn.execute(
                    "UPDATE items SET title=?, body=?, tags=?, price_cents=?, updated_at=?, metadata_json=? WHERE id=?",
                    (title, body, tags, price, upd, meta, uid),
                )
            new_rows = [_make_sqlite_row(rng, max_id + 1 + i, rev=2) for i in range(n_inserts)]
            conn.executemany(
                "INSERT INTO items(id,sku,category,title,body,tags,price_cents,updated_at,metadata_json) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                new_rows,
            )
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        conn.execute("PRAGMA journal_mode = DELETE;")
        if run_vacuum:
            conn.execute("VACUUM;")
    finally:
        conn.close()
    for suffix in ("-wal", "-shm"):
        side = Path(str(target_path) + suffix)
        if side.exists():
            side.unlink()
    return {
        "updatedRows": len(update_ids),
        "insertedRows": n_inserts,
        "vacuum": run_vacuum,
        "bytes": target_path.stat().st_size,
    }


def validate_sqlite_catalog(path: Path) -> dict[str, object]:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        (integrity,) = conn.execute("PRAGMA integrity_check;").fetchone()
        if integrity != "ok":
            raise ValueError(f"SQLite integrity_check failed: {integrity}")
        (page_size,) = conn.execute("PRAGMA page_size;").fetchone()
        (row_count,) = conn.execute("SELECT count(*) FROM items;").fetchone()
        (fts_hits,) = conn.execute("SELECT count(*) FROM items_fts WHERE items_fts MATCH 'vector OR tensor';").fetchone()
        if fts_hits <= 0:
            raise ValueError("FTS5 query returned 0 rows unexpectedly")
        return {"integrity": integrity, "pageSize": page_size, "rows": row_count, "ftsHits": fts_hits}
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Vertical 3B: Real GGUF v3 Model File (64 MiB default, 4 MiB mirror)
# ---------------------------------------------------------------------------

GGUF_TYPE_UINT32 = 4
GGUF_TYPE_FLOAT32 = 6
GGUF_TYPE_STRING = 8
GGUF_TYPE_ARRAY = 9

GGML_TYPE_F32 = 0
GGML_TYPE_Q4_K = 12


def _gguf_str(s: str) -> bytes:
    b = s.encode("utf-8")
    return struct.pack("<Q", len(b)) + b


def _gguf_kv(key: str, vtype: int, payload: bytes) -> bytes:
    return _gguf_str(key) + struct.pack("<I", vtype) + payload


def write_gguf_v3(
    path: Path,
    *,
    scale_mib: int = 64,
    variant: str = "base",  # "base" | "meta-shift" | "lora-2pct" | "requant"
) -> dict[str, object]:
    """Write a spec-accurate GGUF v3 model file with 32-byte aligned Q4_K-like high-entropy tensors."""
    alignment = 32
    base_seed = SEEDS["v3_gguf_base"]
    lora_seed = SEEDS["v3_gguf_lora"]
    requant_seed = SEEDS["v3_gguf_requant"]

    # 34 tensors: token_embd + 8 layers * 4 projections + output_norm + output
    # Total weight bytes = scale_mib MiB exactly (32 big Q4_K tensors + 2 small F32 norms).
    total_target_bytes = scale_mib * 1024 * 1024
    norm_bytes = 4096  # 1024 float32s per norm
    big_count = 32
    # Each Q4_K block is 144 bytes (256 weights); round each big tensor size to multiple of 144*2 = 288
    raw_each = (total_target_bytes - 2 * norm_bytes) // big_count
    big_each = (raw_each // 288) * 288

    tensor_specs: list[tuple[str, tuple[int, ...], int, int]] = []
    # (name, dims, ggml_type, byte_size)
    tensor_specs.append(("token_embd.weight", (big_each // 144 * 256,), GGML_TYPE_Q4_K, big_each))
    idx_counter = 1
    for layer in range(8):
        for proj in ("attn_q", "attn_k", "attn_v", "ffn_gate"):
            if idx_counter < big_count - 1:
                tensor_specs.append((f"blk.{layer}.{proj}.weight", (512, (big_each // 144 * 256) // 512), GGML_TYPE_Q4_K, big_each))
                idx_counter += 1
    tensor_specs.append(("output_norm.weight", (norm_bytes // 4,), GGML_TYPE_F32, norm_bytes))
    tensor_specs.append(("output.weight", (big_each // 144 * 256,), GGML_TYPE_Q4_K, big_each))

    # Metadata KVs
    chat_template = (
        "{% for message in messages %}"
        "<|im_start|>{{ message['role'] }}\n{{ message['content'] }}<|im_end|>\n"
        "{% endfor %}{% if add_generation_prompt %}<|im_start|>assistant\n{% endif %}"
    )
    model_name = "chunkshift-r1-demo-q4_k_m-v1"
    file_type = 15  # Q4_K_M
    if variant == "meta-shift":
        # Expand chat_template by +512+ bytes to shift every downstream tensor offset!
        chat_template += (
            "\n{% if tools %}<|tool_defs|>"
            + "".join(f"{{% if tool_{i} %}}call_{i}({{args_{i}}}){{% endif %}}" for i in range(18))
            + "<|/tool_defs|>{% endif %}\n"
        )
        model_name = "chunkshift-r1-demo-q4_k_m-v1-chat-tools-updated"
    elif variant == "lora-2pct":
        model_name = "chunkshift-r1-demo-q4_k_m-v1-lora-merged"
    elif variant == "requant":
        model_name = "chunkshift-r1-demo-q5_k_m-v2-requantized"
        file_type = 17  # Q5_K_M

    tok_count = 1024 if scale_mib >= 16 else 256
    tok_array = bytearray(struct.pack("<IQ", GGUF_TYPE_STRING, tok_count))
    for t in range(tok_count):
        tok_array.extend(_gguf_str(f"tok_{t:04d}"))

    kvs = [
        _gguf_kv("general.architecture", GGUF_TYPE_STRING, _gguf_str("llama")),
        _gguf_kv("general.name", GGUF_TYPE_STRING, _gguf_str(model_name)),
        _gguf_kv("general.alignment", GGUF_TYPE_UINT32, struct.pack("<I", alignment)),
        _gguf_kv("general.file_type", GGUF_TYPE_UINT32, struct.pack("<I", file_type)),
        _gguf_kv("general.quantization_version", GGUF_TYPE_UINT32, struct.pack("<I", 2)),
        _gguf_kv("llama.context_length", GGUF_TYPE_UINT32, struct.pack("<I", 8192)),
        _gguf_kv("llama.embedding_length", GGUF_TYPE_UINT32, struct.pack("<I", 1024)),
        _gguf_kv("llama.block_count", GGUF_TYPE_UINT32, struct.pack("<I", 8)),
        _gguf_kv("llama.attention.head_count", GGUF_TYPE_UINT32, struct.pack("<I", 16)),
        _gguf_kv("llama.attention.layer_norm_rms_epsilon", GGUF_TYPE_FLOAT32, struct.pack("<f", 1e-5)),
        _gguf_kv("tokenizer.ggml.model", GGUF_TYPE_STRING, _gguf_str("gpt2")),
        _gguf_kv("tokenizer.ggml.tokens", GGUF_TYPE_ARRAY, bytes(tok_array)),
        _gguf_kv("tokenizer.chat_template", GGUF_TYPE_STRING, _gguf_str(chat_template)),
    ]

    # Build tensor info table with 32-byte relative offsets
    tensor_infos = bytearray()
    rel_ofs = 0
    offsets = []
    for name, dims, gtype, bsize in tensor_specs:
        tensor_infos.extend(_gguf_str(name))
        tensor_infos.extend(struct.pack("<I", len(dims)))
        for d in dims:
            tensor_infos.extend(struct.pack("<Q", d))
        tensor_infos.extend(struct.pack("<IQ", gtype, rel_ofs))
        offsets.append(rel_ofs)
        rel_ofs = _align_up(rel_ofs + bsize, alignment)

    # Which tensor(s) change in lora-2pct? 1 big tensor (~3.1% of 32) or 64% of 1 tensor = exact 2.00%
    lora_changed_bytes = int(total_target_bytes * 0.02)

    with path.open("wb") as f:
        f.write(b"GGUF")
        f.write(struct.pack("<IQQ", 3, len(tensor_specs), len(kvs)))
        for kv in kvs:
            f.write(kv)
        f.write(tensor_infos)
        # Align to 32 bytes before tensor data section
        header_end = f.tell()
        data_start = _align_up(header_end, alignment)
        if data_start > header_end:
            f.write(b"\x00" * (data_start - header_end))

        for t_idx, (name, _dims, gtype, bsize) in enumerate(tensor_specs):
            target_pos = data_start + offsets[t_idx]
            cur = f.tell()
            if cur < target_pos:
                f.write(b"\x00" * (target_pos - cur))

            if variant == "requant":
                t_seed = requant_seed + t_idx * 97
                payload = _make_gguf_tensor(t_seed, bsize, gtype)
            elif variant == "lora-2pct" and name == "blk.7.attn_q.weight":
                base_payload = bytearray(_make_gguf_tensor(base_seed + t_idx * 97, bsize, gtype))
                mut_len = min(bsize, lora_changed_bytes)
                base_payload[:mut_len] = _make_gguf_tensor(lora_seed + t_idx * 97, mut_len, gtype)
                payload = bytes(base_payload)
            else:
                payload = _make_gguf_tensor(base_seed + t_idx * 97, bsize, gtype)
            f.write(payload)

    return {
        "format": "gguf-v3",
        "variant": variant,
        "tensorCount": len(tensor_specs),
        "kvCount": len(kvs),
        "tensorDataStart": data_start,
        "fileBytes": path.stat().st_size,
    }


def _make_gguf_tensor(seed: int, size: int, gtype: int) -> bytes:
    rng = random.Random(seed)
    if gtype == GGML_TYPE_F32:
        vals = array.array("f", (1.0 + rng.uniform(-0.12, 0.12) for _ in range(size // 4)))
        return vals.tobytes()
    # High-entropy Q4_K quantized weight blocks (realistic ~7.9 bits/byte, essentially incompressible)
    return rng.randbytes(size)


def validate_gguf_v3(path: Path) -> dict[str, object]:
    raw = path.read_bytes()
    if raw[0:4] != b"GGUF":
        raise ValueError("Invalid GGUF magic")
    ver, tensor_count, kv_count = struct.unpack_from("<IQQ", raw, 4)
    if ver != 3:
        raise ValueError(f"Expected GGUF v3, got {ver}")
    pos = 24

    def read_str() -> str:
        nonlocal pos
        (slen,) = struct.unpack_from("<Q", raw, pos)
        pos += 8
        s = raw[pos:pos + slen].decode("utf-8")
        pos += slen
        return s

    def skip_val(vtype: int) -> None:
        nonlocal pos
        if vtype in (0, 1, 7):
            pos += 1
        elif vtype in (2, 3):
            pos += 2
        elif vtype in (4, 5, 6):
            pos += 4
        elif vtype in (10, 11, 12):
            pos += 8
        elif vtype == 8:
            read_str()
        elif vtype == 9:
            elem_type, count = struct.unpack_from("<IQ", raw, pos)
            pos += 12
            for _ in range(count):
                skip_val(elem_type)
        else:
            raise ValueError(f"Unknown GGUF KV type {vtype}")

    alignment = 32
    for _ in range(kv_count):
        k = read_str()
        (vtype,) = struct.unpack_from("<I", raw, pos)
        pos += 4
        if k == "general.alignment" and vtype == GGUF_TYPE_UINT32:
            (alignment,) = struct.unpack_from("<I", raw, pos)
            pos += 4
        else:
            skip_val(vtype)

    max_end = 0
    for _ in range(tensor_count):
        _name = read_str()
        (ndims,) = struct.unpack_from("<I", raw, pos)
        pos += 4
        dims = struct.unpack_from(f"<{ndims}Q", raw, pos)
        pos += 8 * ndims
        gtype, ofs = struct.unpack_from("<IQ", raw, pos)
        pos += 12
        if ofs % alignment != 0:
            raise ValueError(f"Unaligned GGUF tensor offset {ofs}")
        numel = 1
        for d in dims:
            numel *= d
        bsize = numel * 4 if gtype == GGML_TYPE_F32 else (numel // 256) * 144
        max_end = max(max_end, ofs + bsize)

    data_start = _align_up(pos, alignment)
    if data_start % alignment != 0:
        raise ValueError("Bad GGUF data alignment")
    if data_start + max_end > len(raw):
        raise ValueError("GGUF tensor section truncated")
    return {
        "magic": "GGUF",
        "version": ver,
        "tensors": tensor_count,
        "kvs": kv_count,
        "dataStart": data_start,
        "fileBytes": len(raw),
    }


# ---------------------------------------------------------------------------
# Vertical 3C: Real ONNX Protobuf Wire-Format ModelProto (64 MiB default)
# ---------------------------------------------------------------------------

def _pb_varint(val: int) -> bytes:
    out = bytearray()
    v = val & 0xFFFFFFFFFFFFFFFF
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _pb_field_varint(field_num: int, val: int) -> bytes:
    return _pb_varint((field_num << 3) | 0) + _pb_varint(val)


def _pb_field_bytes(field_num: int, data: bytes) -> bytes:
    return _pb_varint((field_num << 3) | 2) + _pb_varint(len(data)) + data


def _pb_field_str(field_num: int, text: str) -> bytes:
    return _pb_field_bytes(field_num, text.encode("utf-8"))


# Realistic Gaussian-like IEEE-754 float32 high-byte translation table (strictly finite, ~[-0.125, +0.125])
_FLOAT32_EXP_MAP = bytes(
    [
        # Positive & negative exponents clustered around 2^-4 .. 2^-8 (0x3b..0x3d, 0xbb..0xbd)
        (0x3B, 0x3C, 0x3C, 0x3D, 0x3D, 0x3D, 0xBB, 0xBC, 0xBC, 0xBD, 0xBD, 0xBD)[i % 12]
        for i in range(256)
    ]
)


def _make_float32_weights(seed: int, byte_size: int) -> bytes:
    """Fast deterministic finite IEEE-754 float32 weights with realistic NN exponent distribution."""
    assert byte_size % 4 == 0
    rng = random.Random(seed)
    buf = bytearray(rng.randbytes(byte_size))
    # Map every 4th byte (sign + upper 7 bits of exponent in LE float32) onto realistic NN exponents
    buf[3::4] = bytes(buf[3::4]).translate(_FLOAT32_EXP_MAP)
    return bytes(buf)


def _pb_node(name: str, op_type: str, inputs: list[str], outputs: list[str]) -> bytes:
    parts = []
    for inp in inputs:
        parts.append(_pb_field_str(1, inp))
    for out in outputs:
        parts.append(_pb_field_str(2, out))
    parts.append(_pb_field_str(3, name))
    parts.append(_pb_field_str(4, op_type))
    return b"".join(parts)


def _pb_tensor(name: str, dims: list[int], raw_data: bytes, data_type: int = 1) -> bytes:
    packed_dims = b"".join(_pb_varint(d) for d in dims)
    return (
        _pb_field_bytes(1, packed_dims)
        + _pb_field_varint(2, data_type)
        + _pb_field_str(8, name)
        + _pb_field_bytes(9, raw_data)
    )


def _pb_value_info(name: str) -> bytes:
    return _pb_field_str(1, name)


def write_onnx_model(
    path: Path,
    *,
    scale_mib: int = 64,
    variant: str = "base",  # "base" | "meta-postproc" | "head-2pct" | "full-retrain"
) -> dict[str, object]:
    """Write a spec-accurate ONNX protobuf wire-format ModelProto (~64 MiB across 48 float32 initializers)."""
    base_seed = SEEDS["v3_onnx_base"]
    head_seed = SEEDS["v3_onnx_head"]
    retrain_seed = SEEDS["v3_onnx_retrain"]

    n_init = 48
    # 48 initializers totaling ~scale_mib MiB -> 1 head initializer = 1/48 = 2.083%!
    floats_per_init = (scale_mib * 1024 * 1024) // (n_init * 4)
    # Factor into 2D matrix (256, floats_per_init // 256)
    cols = max(1, floats_per_init // 256)
    rows = 256
    bytes_per_init = rows * cols * 4

    nodes = []
    for i in range(n_init):
        op = ("MatMul", "Conv", "LayerNormalization", "Gelu")[i % 4]
        nodes.append(_pb_node(f"layer_{i:02d}", op, [f"act_{i}", f"w_{i:02d}"], [f"act_{i + 1}"]))

    model_version = 1
    doc_string = "ChunkShift R1 ONNX benchmark model v1"
    meta_props = [("framework", "chunkshift-bench"), ("quantization", "fp32")]

    if variant == "meta-postproc":
        model_version = 2
        doc_string = "ChunkShift R1 ONNX benchmark model v2 with Cast+Softmax post-processing"
        meta_props.append(("postproc", "cast_fp32_softmax_topk_v2"))
        # Appending nodes to GraphProto.node (field 1) precedes initializer (field 5) -> shifts all 64 MiB weights!
        nodes.append(_pb_node("post_cast", "Cast", [f"act_{n_init}"], ["logits_fp32"]))
        nodes.append(_pb_node("post_softmax", "Softmax", ["logits_fp32"], ["probs_out"]))
    elif variant == "head-2pct":
        model_version = 2
        doc_string = "ChunkShift R1 ONNX benchmark model v2 fine-tuned classification head"
        meta_props.append(("finetune", "head_only_2pct"))
    elif variant == "full-retrain":
        model_version = 2
        doc_string = "ChunkShift R1 ONNX benchmark model v2 fully retrained weights"
        meta_props.append(("finetune", "full_retrain"))

    graph_parts = bytearray()
    # Field 1: repeated NodeProto node
    for nd in nodes:
        graph_parts.extend(_pb_field_bytes(1, nd))
    # Field 2: string name
    graph_parts.extend(_pb_field_str(2, "chunkshift_r1_graph"))
    # Field 5: repeated TensorProto initializer
    for i in range(n_init):
        if variant == "full-retrain":
            w_bytes = _make_float32_weights(retrain_seed + i * 31, bytes_per_init)
        elif variant == "head-2pct" and i == n_init - 1:
            w_bytes = _make_float32_weights(head_seed + i * 31, bytes_per_init)
        else:
            w_bytes = _make_float32_weights(base_seed + i * 31, bytes_per_init)
        t_pb = _pb_tensor(f"w_{i:02d}", [rows, cols], w_bytes, data_type=1)
        graph_parts.extend(_pb_field_bytes(5, t_pb))
    # Field 11/12: input / output ValueInfoProto
    graph_parts.extend(_pb_field_bytes(11, _pb_value_info("act_0")))
    graph_parts.extend(_pb_field_bytes(12, _pb_value_info("probs_out" if variant == "meta-postproc" else f"act_{n_init}")))

    opset_pb = _pb_field_str(1, "") + _pb_field_varint(2, 18)

    model_parts = bytearray()
    model_parts.extend(_pb_field_varint(1, 9))  # ir_version = 9
    model_parts.extend(_pb_field_str(2, "chunkshift-bench"))
    model_parts.extend(_pb_field_str(3, "1.0.0"))
    model_parts.extend(_pb_field_varint(5, model_version))
    model_parts.extend(_pb_field_str(6, doc_string))
    model_parts.extend(_pb_field_bytes(7, bytes(graph_parts)))
    model_parts.extend(_pb_field_bytes(8, opset_pb))
    for k, v in meta_props:
        entry = _pb_field_str(1, k) + _pb_field_str(2, v)
        model_parts.extend(_pb_field_bytes(14, entry))

    path.write_bytes(bytes(model_parts))
    return {
        "format": "onnx-protobuf-ir9",
        "variant": variant,
        "nodes": len(nodes),
        "initializers": n_init,
        "weightBytes": n_init * bytes_per_init,
        "fileBytes": len(model_parts),
    }


def _pb_iter_fields(data: bytes) -> Iterable[tuple[int, int, int | bytes]]:
    pos = 0
    end = len(data)
    while pos < end:
        tag, pos = _pb_read_varint(data, pos)
        fnum = tag >> 3
        wtype = tag & 0x7
        if wtype == 0:
            val, pos = _pb_read_varint(data, pos)
            yield (fnum, wtype, val)
        elif wtype == 2:
            length, pos = _pb_read_varint(data, pos)
            if pos + length > end:
                raise ValueError("Truncated protobuf length-delimited field")
            yield (fnum, wtype, data[pos:pos + length])
            pos += length
        else:
            raise ValueError(f"Unexpected protobuf wire type {wtype}")


def _pb_read_varint(data: bytes, pos: int) -> tuple[int, int]:
    shift = 0
    val = 0
    while True:
        b = data[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            return val, pos
        shift += 7
        if shift > 63:
            raise ValueError("Malformed protobuf varint")


def validate_onnx_model(path: Path) -> dict[str, object]:
    raw = path.read_bytes()
    ir_version = None
    graph_bytes = None
    for fnum, wtype, val in _pb_iter_fields(raw):
        if fnum == 1 and wtype == 0:
            ir_version = val
        elif fnum == 7 and wtype == 2:
            assert isinstance(val, bytes)
            graph_bytes = val
    if ir_version != 9 or graph_bytes is None:
        raise ValueError(f"Invalid ONNX ModelProto: ir_version={ir_version}")

    nodes = 0
    initializers = 0
    total_weights = 0
    for fnum, wtype, val in _pb_iter_fields(graph_bytes):
        if fnum == 1 and wtype == 2:
            nodes += 1
        elif fnum == 5 and wtype == 2:
            assert isinstance(val, bytes)
            initializers += 1
            dims: list[int] = []
            raw_len = 0
            for tf, tw, tv in _pb_iter_fields(val):
                if tf == 1 and tw == 2:
                    assert isinstance(tv, bytes)
                    p = 0
                    while p < len(tv):
                        d, p = _pb_read_varint(tv, p)
                        dims.append(d)
                elif tf == 9 and tw == 2:
                    assert isinstance(tv, bytes)
                    raw_len = len(tv)
            expected = 4
            for d in dims:
                expected *= d
            if raw_len != expected:
                raise ValueError(f"ONNX TensorProto raw_data mismatch: {raw_len} != {expected}")
            total_weights += raw_len
    return {"irVersion": ir_version, "nodes": nodes, "initializers": initializers, "weightBytes": total_weights}


# ---------------------------------------------------------------------------
# Vertical 4: Realistic Desktop App Folder (~162 MiB, ~115 files)
# ---------------------------------------------------------------------------

def _find_dotnet_runtime_dir() -> Path:
    candidates = [
        Path(os.environ.get("DOTNET_ROOT", "/home/antigravity/.dotnet")) / "shared/Microsoft.NETCore.App/11.0.1",
        Path("/home/antigravity/.dotnet/shared/Microsoft.NETCore.App/11.0.1"),
        Path("/home/antigravity/.dotnet/shared/Microsoft.NETCore.App/10.0.8"),
        Path("/usr/share/dotnet/shared/Microsoft.NETCore.App"),
    ]
    for c in candidates:
        if c.is_dir():
            if list(c.glob("*.dll")):
                return c
            # Check versioned subdirs
            subdirs = sorted((p for p in c.iterdir() if p.is_dir()), reverse=True)
            for sd in subdirs:
                if list(sd.glob("*.dll")):
                    return sd
    raise RuntimeError("Could not locate .NET shared runtime DLL directory for Vertical 4.")


def _make_app_binary(seed: int, size: int, base_pe: bytes, mutated_fraction: float = 0.0, mut_seed: int = 0) -> bytes:
    """Deterministic PE/IL-prefixed app assembly (~0.75-1.2 MiB) with optional realistic code/metadata edits."""
    rng = random.Random(seed)
    out = bytearray(size)
    prefix = base_pe[:min(len(base_pe), size // 2)]
    out[:len(prefix)] = prefix
    # Fill remaining IL/resource tables with structured deterministic code-like blocks
    pos = len(prefix)
    tbl = [rng.randbytes(256) for _ in range(32)]
    idx = 0
    while pos < size:
        blk = bytearray(tbl[idx & 31])
        blk[0] = (idx >> 0) & 0xFF
        blk[1] = (idx >> 8) & 0xFF
        n = min(len(blk), size - pos)
        out[pos:pos + n] = blk[:n]
        pos += n
        idx += 1

    if mutated_fraction > 0.0:
        mrng = random.Random(mut_seed)
        # Mutate scattered 4 KiB IL/metadata blocks across the assembly
        n_blocks = max(1, int((size // 4096) * mutated_fraction))
        chosen = sorted(mrng.sample(range(1, size // 4096), min(n_blocks, (size // 4096) - 1)))
        for bi in chosen:
            off = bi * 4096
            out[off:off + 4096] = mrng.randbytes(4096)
    return bytes(out)


def build_desktop_app_base(base_dir: Path, *, scale_mib: int = 64) -> dict[str, object]:
    """Build the realistic Avalonia-style / .NET Desktop App v1 directory (~162 MiB at scale_mib=64)."""
    if base_dir.exists():
        shutil.rmtree(base_dir)
    (base_dir / "runtime").mkdir(parents=True)
    (base_dir / "app").mkdir(parents=True)
    (base_dir / "assets/themes").mkdir(parents=True)
    (base_dir / "assets/fonts").mkdir(parents=True)
    (base_dir / "assets/icons").mkdir(parents=True)
    (base_dir / "data").mkdir(parents=True)

    div = 64 // scale_mib
    seed = SEEDS["v4_desktop_base"]
    rng = random.Random(seed)

    # 1. Real compiled .NET runtime DLLs (~25 MiB at full scale)
    rt_src = _find_dotnet_runtime_dir()
    rt_target_bytes = (25 * 1024 * 1024) // div
    rt_bytes = 0
    rt_count = 0
    sample_pe_bytes = b""
    for dll in sorted(rt_src.glob("*.dll")):
        sz = dll.stat().st_size
        if not sample_pe_bytes and sz >= 200_000:
            sample_pe_bytes = dll.read_bytes()
        if rt_bytes + sz > rt_target_bytes and rt_count >= 10:
            continue
        shutil.copy2(dll, base_dir / "runtime" / dll.name)
        rt_bytes += sz
        rt_count += 1
        if rt_bytes >= rt_target_bytes:
            break

    # 2. App binaries & configs (~2.0 MiB)
    (base_dir / "app/MyApp.dll").write_bytes(
        _make_app_binary(seed + 10, (1200 * 1024) // div, sample_pe_bytes)
    )
    (base_dir / "app/MyApp.UI.dll").write_bytes(
        _make_app_binary(seed + 11, (750 * 1024) // div, sample_pe_bytes)
    )
    (base_dir / "app/MyApp.deps.json").write_text(
        json.dumps({"runtimeTarget": "net11.0", "appVersion": "1.0.0", "libraries": {f"Pkg.{i}": "1.0.0" for i in range(400)}}, indent=2),
        encoding="utf-8",
    )
    (base_dir / "app/appsettings.json").write_text(
        json.dumps({"Version": "1.0.0", "FeatureFlags": {f"Flag{i}": (i % 2 == 0) for i in range(120)}}, indent=2),
        encoding="utf-8",
    )

    # 3. UI assets (~7.0 MiB across 59 files)
    for i in range(8):
        (base_dir / f"assets/themes/theme_{i:02d}.axaml").write_bytes(
            _make_script(seed + 100 + i, max(4096, (64 * 1024) // div), revision=1)
        )
    for i in range(6):
        (base_dir / f"assets/fonts/font_{i:02d}.ttf").write_bytes(
            _make_mesh_buffer(seed + 200 + i, max(16384, (512 * 1024) // div))
        )
    for i in range(45):
        # PNG magic header + high-entropy compressed icon payload
        ic_sz = max(4096, (80 * 1024) // div)
        ic = bytearray(b"\x89PNG\r\n\x1a\n") + bytearray(rng.randbytes(ic_sz - 8))
        (base_dir / f"assets/icons/icon_{i:02d}.png").write_bytes(bytes(ic))

    # 4. Local SQLite + FTS5 catalog DB (~64 MiB at scale_mib=64)
    row_count = max(1200, 29000 // div)
    db_info = create_sqlite_catalog(base_dir / "data/catalog.db", row_count=row_count, seed=SEEDS["v3_sqlite_base"])

    # 5. Local uncompressed resource bundle (.pak, ~64 MiB at scale_mib=64)
    pak_assets_v1 = build_game_assets(scale_mib=scale_mib, variant="v1")
    pak_info = write_unreal_pak(base_dir / "data/resources.pak", pak_assets_v1, per_asset_zstd=False)

    total_files = sum(1 for p in base_dir.rglob("*") if p.is_file())
    total_bytes = sum(p.stat().st_size for p in base_dir.rglob("*") if p.is_file())
    return {
        "runtimeDlls": rt_count,
        "runtimeBytes": rt_bytes,
        "dbBytes": db_info["bytes"],
        "pakEntries": pak_info["entries"],
        "totalFiles": total_files,
        "totalBytes": total_bytes,
    }


def _mutate_pak_assets_for_desktop(scale_mib: int, pct: int) -> list[LogicalAsset]:
    """Produce a 2% or 10% asset mutation over the base 64 MiB logical asset set."""
    div = 64 // scale_mib
    base = {a.path: a.data for a in build_game_assets(scale_mib=scale_mib, variant="v1")}
    mseed = SEEDS["v4_desktop_small"] if pct == 2 else SEEDS["v4_desktop_heavy"]
    if pct == 2:
        # ~2.2% of 64 MiB (~1.4 MiB): 1 mesh (1.5 MiB) partial/full + 2 scripts
        base["meshes/mesh_03.mesh"] = _make_mesh_buffer(mseed + 1, (1536 * 1024) // div)
        base["scripts/scr_01.gd"] = _make_script(mseed + 2, (128 * 1024) // div, revision=2)
    elif pct == 10:
        # ~10.2% of 64 MiB (~6.5 MiB): 2 textures (4 MiB) + 1 audio (2 MiB) + 1 level (0.5 MiB)
        base["textures/tex_02.dds"] = _make_dds_texture(mseed + 1, (2 * 1024 * 1024) // div)
        base["textures/tex_07.dds"] = _make_dds_texture(mseed + 2, (2 * 1024 * 1024) // div)
        base["audio/sfx_03.wav"] = _make_wav_audio(mseed + 3, (2 * 1024 * 1024) // div)
        base["levels/lvl_04.scn"] = _make_level_scene(mseed + 4, (512 * 1024) // div, revision=2)
    else:
        raise ValueError(f"Unsupported desktop PAK churn pct={pct}")
    return [LogicalAsset(p, base[p]) for p in sorted(base.keys())]


def build_desktop_app_release(
    base_dir: Path,
    target_dir: Path,
    *,
    transition: str,  # "code-only" | "code-small-data" | "code-heavy-data"
    scale_mib: int = 64,
) -> dict[str, object]:
    """Create a v2 Desktop App directory from v1 for one of the 3 release transitions."""
    if target_dir.exists():
        shutil.rmtree(target_dir)
    shutil.copytree(base_dir, target_dir)

    div = 64 // scale_mib
    base_seed = SEEDS["v4_desktop_base"]
    code_seed = SEEDS["v4_desktop_code"]
    rt_src = _find_dotnet_runtime_dir()
    sample_pe_bytes = next(p.read_bytes() for p in sorted(rt_src.glob("*.dll")) if p.stat().st_size >= 200_000)

    # All 3 transitions update app code/configs + 2 icons (~2.06 MiB total)
    (target_dir / "app/MyApp.dll").write_bytes(
        _make_app_binary(base_seed + 10, (1200 * 1024) // div, sample_pe_bytes, mutated_fraction=0.20, mut_seed=code_seed + 1)
    )
    (target_dir / "app/MyApp.UI.dll").write_bytes(
        _make_app_binary(base_seed + 11, (750 * 1024) // div, sample_pe_bytes, mutated_fraction=0.15, mut_seed=code_seed + 2)
    )
    (target_dir / "app/MyApp.deps.json").write_text(
        json.dumps({"runtimeTarget": "net11.0", "appVersion": "1.1.0", "libraries": {f"Pkg.{i}": "1.1.0" if i < 10 else "1.0.0" for i in range(400)}}, indent=2),
        encoding="utf-8",
    )
    (target_dir / "app/appsettings.json").write_text(
        json.dumps({"Version": "1.1.0", "FeatureFlags": {f"Flag{i}": (i % 3 == 0) for i in range(120)}}, indent=2),
        encoding="utf-8",
    )
    irng = random.Random(code_seed + 3)
    for icon_idx in (3, 17):
        ic_sz = max(4096, (80 * 1024) // div)
        (target_dir / f"assets/icons/icon_{icon_idx:02d}.png").write_bytes(b"\x89PNG\r\n\x1a\n" + irng.randbytes(ic_sz - 8))

    if transition == "code-only":
        pass  # catalog.db and resources.pak remain bit-identical!
    elif transition == "code-small-data":
        mutate_sqlite_catalog(
            base_dir / "data/catalog.db",
            target_dir / "data/catalog.db",
            churn_pct=2.0,
            seed=SEEDS["v4_desktop_small"],
            run_vacuum=False,
        )
        write_unreal_pak(
            target_dir / "data/resources.pak",
            _mutate_pak_assets_for_desktop(scale_mib, 2),
            per_asset_zstd=False,
        )
    elif transition == "code-heavy-data":
        mutate_sqlite_catalog(
            base_dir / "data/catalog.db",
            target_dir / "data/catalog.db",
            churn_pct=10.0,
            seed=SEEDS["v4_desktop_heavy"],
            run_vacuum=False,
        )
        write_unreal_pak(
            target_dir / "data/resources.pak",
            _mutate_pak_assets_for_desktop(scale_mib, 10),
            per_asset_zstd=False,
        )
    else:
        raise ValueError(f"Unknown transition={transition}")

    total_bytes = sum(p.stat().st_size for p in target_dir.rglob("*") if p.is_file())
    return {"transition": transition, "totalBytes": total_bytes}


# ---------------------------------------------------------------------------
# Comprehensive Self-Test (validates every binary container format!)
# ---------------------------------------------------------------------------

def run_self_test(scale_mib: int = 4) -> dict[str, object]:
    """Generate and structurally validate every format in V1, V3, and V4 at `scale_mib`."""
    t0 = time.perf_counter()
    report: dict[str, object] = {"scaleMiB": scale_mib, "lz4Version": get_lz4().version_number, "sqliteVersion": sqlite3.sqlite_version}
    with tempfile.TemporaryDirectory(prefix="chunkshift-gen-selftest-") as td:
        root = Path(td)

        # V1: Game Containers
        v1_assets = build_game_assets(scale_mib=scale_mib, variant="v1")
        v2_assets = build_game_assets(scale_mib=scale_mib, variant="v2")
        assert sum(len(a.data) for a in v1_assets) == scale_mib * 1024 * 1024

        pck_s = root / "v1_shifted.pck"
        write_godot_pck(pck_s, v1_assets, alignment=32, stable_append_order=False)
        report["godot_pck_shifted"] = validate_godot_pck(pck_s)

        pck_a = root / "v2_aligned.pck"
        write_godot_pck(pck_a, v2_assets, alignment=65536, stable_append_order=True)
        report["godot_pck_aligned"] = validate_godot_pck(pck_a)

        for mode in ("uncompressed", "lz4-shifted", "lz4-aligned", "lzma-solid"):
            up = root / f"unity_{mode}.bundle"
            write_unityfs(up, v1_assets if mode != "lz4-aligned" else v2_assets, mode=mode)
            report[f"unityfs_{mode}"] = validate_unityfs(up)

        for per_zstd in (False, True):
            pp = root / f"unreal_{'zstd' if per_zstd else 'raw'}.pak"
            write_unreal_pak(pp, v2_assets, per_asset_zstd=per_zstd)
            report[f"unreal_pak_{'zstd' if per_zstd else 'raw'}"] = validate_unreal_pak(pp)

        # V3A: SQLite + FTS5
        db1 = root / "cat_v1.db"
        db2 = root / "cat_v2_1pct.db"
        db3 = root / "cat_v2_vac.db"
        create_sqlite_catalog(db1, row_count=max(1200, 29000 // (64 // scale_mib)))
        mutate_sqlite_catalog(db1, db2, churn_pct=1.0, seed=SEEDS["v3_sqlite_1pct"], run_vacuum=False)
        mutate_sqlite_catalog(db1, db3, churn_pct=1.0, seed=SEEDS["v3_sqlite_1pct"], run_vacuum=True)
        report["sqlite_base"] = validate_sqlite_catalog(db1)
        report["sqlite_1pct"] = validate_sqlite_catalog(db2)
        report["sqlite_1pct_vacuum"] = validate_sqlite_catalog(db3)

        # V3B: GGUF v3
        for var in ("base", "meta-shift", "lora-2pct", "requant"):
            gp = root / f"model_{var}.gguf"
            write_gguf_v3(gp, scale_mib=scale_mib, variant=var)
            report[f"gguf_{var}"] = validate_gguf_v3(gp)

        # V3C: ONNX Protobuf
        for var in ("base", "meta-postproc", "head-2pct", "full-retrain"):
            op = root / f"model_{var}.onnx"
            write_onnx_model(op, scale_mib=scale_mib, variant=var)
            report[f"onnx_{var}"] = validate_onnx_model(op)

        # V4: Desktop App Folder
        d1 = root / "desktop_v1"
        d2 = root / "desktop_v2_code"
        d3 = root / "desktop_v2_small"
        report["desktop_base"] = build_desktop_app_base(d1, scale_mib=scale_mib)
        report["desktop_code_only"] = build_desktop_app_release(d1, d2, transition="code-only", scale_mib=scale_mib)
        report["desktop_code_small"] = build_desktop_app_release(d1, d3, transition="code-small-data", scale_mib=scale_mib)
        assert sha256_file(d1 / "data/catalog.db") == sha256_file(d2 / "data/catalog.db")
        assert sha256_file(d1 / "data/resources.pak") == sha256_file(d2 / "data/resources.pak")
        assert sha256_file(d1 / "data/catalog.db") != sha256_file(d3 / "data/catalog.db")
        assert sha256_file(d1 / "data/resources.pak") != sha256_file(d3 / "data/resources.pak")
        validate_sqlite_catalog(d3 / "data/catalog.db")
        validate_unreal_pak(d3 / "data/resources.pak")

    report["elapsedSec"] = round(time.perf_counter() - t0, 3)
    report["status"] = "ok"
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="R1 deterministic binary corpus generators & format validator.")
    parser.add_argument("--self-test", action="store_true", help="Generate & structurally validate every format.")
    parser.add_argument("--scale-mib", type=int, default=4, choices=(4, 8, 16, 32, 64), help="Scale in MiB for self-test (default 4).")
    args = parser.parse_args(argv)
    if args.self_test:
        res = run_self_test(scale_mib=args.scale_mib)
        print(json.dumps(res, indent=2, sort_keys=True))
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
