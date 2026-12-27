#!/usr/bin/env python3
"""Independent stdlib-only verifier and decoder for the PROVISIONAL P0 raw pack format.

IMPORTANT: This verifies the pre-freeze provisional P0 wire format used by
ChunkShift.Repository (RawPackWire / RawPackReader). It does NOT freeze Pack v1 (#144)
and must NOT be treated as a frozen production wire specification.

Zero ChunkShift repository imports; uses only Python stdlib (with optional `blake3`
package or external expected-digest manifest for suite 1 logical chunk digests).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys
from dataclasses import dataclass
from typing import BinaryIO, Dict, List, Optional, Tuple

HEADER_MAGIC = b"CSRAWPK0"
FOOTER_MAGIC = b"CSRAWFT0"
TRAILER_MAGIC = b"CSRAWTR0"

HEADER_BYTES = 64
DIR_ENTRY_BYTES = 32
HASH_ENTRY_BYTES = 36
INDEX_ENTRY_BYTES = DIR_ENTRY_BYTES + HASH_ENTRY_BYTES  # 68
FOOTER_BYTES = 64
TRAILER_BYTES = 40
FIXED_BYTES = HEADER_BYTES + FOOTER_BYTES + TRAILER_BYTES  # 168
MINIMUM_PACK_BYTES = FIXED_BYTES + INDEX_ENTRY_BYTES  # 236
FORMAT_VERSION = 1
RAW_ENCODING = 0

SUITE_BLAKE3_256_V1 = 1
SUITE_SHA256_V1 = 2
SUITE_NAMES = {
    SUITE_BLAKE3_256_V1: "chunkshift.blake3-256.v1",
    SUITE_SHA256_V1: "chunkshift.sha256.v1",
}

READ_WINDOW = 64 * 1024

try:
    import blake3 as _blake3_mod  # type: ignore
except ImportError:
    _blake3_mod = None


def _build_crc32c_table() -> Tuple[int, ...]:
    poly = 0x82F63B78
    table = []
    for i in range(256):
        crc = i
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ poly
            else:
                crc >>= 1
        table.append(crc)
    return tuple(table)


_CRC32C_TABLE = _build_crc32c_table()


def crc32c_append(state: int, data: bytes) -> int:
    table = _CRC32C_TABLE
    crc = state & 0xFFFFFFFF
    for b in data:
        crc = table[(crc ^ b) & 0xFF] ^ (crc >> 8)
    return crc


def crc32c(data: bytes) -> int:
    return crc32c_append(0xFFFFFFFF, data) ^ 0xFFFFFFFF


class PackFormatError(ValueError):
    """Raised whenever a provisional P0 pack violates wire, limit, or integrity rules."""


@dataclass(frozen=True)
class ReadLimits:
    max_physical_bytes: int
    max_frames: int
    max_index_bytes: int
    max_frame_bytes: int

    def __post_init__(self) -> None:
        if self.max_physical_bytes < MINIMUM_PACK_BYTES:
            raise ValueError("max_physical_bytes must be >= 236")
        if self.max_frames <= 0:
            raise ValueError("max_frames must be > 0")
        if self.max_index_bytes < INDEX_ENTRY_BYTES:
            raise ValueError("max_index_bytes must be >= 68")
        if self.max_frame_bytes < 0:
            raise ValueError("max_frame_bytes must be >= 0")


@dataclass(frozen=True)
class FrameLocation:
    suite: str
    chunk_id_hex: str
    ordinal: int
    offset: int
    raw_length: int
    stored_length: int
    encoding: int
    crc32c: int


@dataclass(frozen=True)
class VerifiedPack:
    pack_id_hex: str
    pack_digest_hex: str
    suite_code: int
    suite: str
    physical_bytes: int
    frame_count: int
    blake3_verification_mode: str
    locations: List[FrameLocation]
    sorted_ordinals: List[int]


def _read_exact(stream: BinaryIO, length: int) -> bytes:
    if length < 0:
        raise PackFormatError("Negative read length.")
    chunks: List[bytes] = []
    remaining = length
    while remaining > 0:
        take = min(READ_WINDOW, remaining)
        data = stream.read(take)
        if not data or len(data) > take:
            raise PackFormatError("Truncated source or invalid read count.")
        chunks.append(data)
        remaining -= len(data)
    return b"".join(chunks)


def _read_at(stream: BinaryIO, offset: int, length: int) -> bytes:
    stream.seek(offset, os.SEEK_SET)
    return _read_exact(stream, length)


def _stream_length(stream: BinaryIO) -> int:
    stream.seek(0, os.SEEK_END)
    return stream.tell()


def _parse_trailer(data: bytes, physical: int) -> None:
    if len(data) != TRAILER_BYTES:
        raise PackFormatError("Invalid trailer length.")
    magic, footer_off, footer_len, version, flags, phys_len, stored_crc, reserved = struct.unpack(
        "<8sQIHHQII", data
    )
    if magic != TRAILER_MAGIC:
        raise PackFormatError("Invalid trailer magic.")
    if footer_off != physical - (FOOTER_BYTES + TRAILER_BYTES) or footer_len != FOOTER_BYTES:
        raise PackFormatError("Invalid footer extent in trailer.")
    if version != FORMAT_VERSION or flags != 0 or reserved != 0:
        raise PackFormatError("Unsupported trailer version, flags, or reserved field.")
    if phys_len != physical:
        raise PackFormatError("Trailer physical length mismatch.")
    if stored_crc != crc32c(data[:32]):
        raise PackFormatError("Trailer CRC32C mismatch.")


def _parse_footer(data: bytes, physical: int, limits: ReadLimits) -> Tuple[int, int, int, int]:
    if len(data) != FOOTER_BYTES:
        raise PackFormatError("Invalid footer length.")
    (
        magic,
        count,
        flags,
        payload_bytes,
        dir_off,
        dir_bytes,
        hash_off,
        hash_bytes,
        reserved,
    ) = struct.unpack("<8sIIQQQQQQ", data)
    if magic != FOOTER_MAGIC:
        raise PackFormatError("Invalid footer magic.")
    if flags != 0 or reserved != 0:
        raise PackFormatError("Unsupported footer flags or reserved field.")
    if count == 0 or count > limits.max_frames:
        raise PackFormatError("Frame count outside limits.")

    expected_dir_bytes = DIR_ENTRY_BYTES * count
    expected_hash_bytes = HASH_ENTRY_BYTES * count
    expected_index_bytes = expected_dir_bytes + expected_hash_bytes
    if expected_index_bytes > limits.max_index_bytes:
        raise PackFormatError("Index bytes outside limits.")
    if expected_index_bytes > physical - FIXED_BYTES:
        raise PackFormatError("Index exceeds file extent.")

    expected_payload = physical - FIXED_BYTES - expected_index_bytes
    expected_dir_off = HEADER_BYTES + expected_payload
    expected_hash_off = expected_dir_off + expected_dir_bytes
    if (
        payload_bytes != expected_payload
        or dir_off != expected_dir_off
        or dir_bytes != expected_dir_bytes
        or hash_off != expected_hash_off
        or hash_bytes != expected_hash_bytes
    ):
        raise PackFormatError("Footer sections are not canonical and contiguous.")
    return count, expected_dir_off, expected_dir_bytes, expected_index_bytes


def _parse_header(data: bytes) -> Tuple[str, int]:
    if len(data) != HEADER_BYTES:
        raise PackFormatError("Invalid header length.")
    magic, version, hdr_len, suite_code, flags, pack_id, res0, res1 = struct.unpack(
        "<8sHHH H32sQQ".replace(" ", ""), data
    )
    if magic != HEADER_MAGIC:
        raise PackFormatError("Invalid header magic.")
    if version != FORMAT_VERSION or hdr_len != HEADER_BYTES or flags != 0 or res0 != 0 or res1 != 0:
        raise PackFormatError("Unsupported header version, length, flags, or reserved field.")
    if suite_code not in SUITE_NAMES:
        raise PackFormatError(f"Unknown hash suite code: {suite_code}.")
    return pack_id.hex(), suite_code


def _parse_index(
    index_bytes: bytes,
    count: int,
    dir_off: int,
    dir_bytes: int,
    suite_code: int,
    max_frame_bytes: int,
) -> Tuple[List[FrameLocation], List[int]]:
    suite_name = SUITE_NAMES[suite_code]
    dir_entries: List[Tuple[int, int, int, int]] = []
    next_off = HEADER_BYTES
    for ordinal in range(count):
        base = ordinal * DIR_ENTRY_BYTES
        offset, raw_len, stored_len, frame_crc, encoding, flags = struct.unpack_from(
            "<QQQIHH", index_bytes, base
        )
        if (
            offset != next_off
            or raw_len != stored_len
            or raw_len > max_frame_bytes
            or raw_len > (dir_off - next_off)
            or encoding != RAW_ENCODING
            or flags != 0
        ):
            raise PackFormatError(f"Invalid raw frame extent, encoding, or flags at ordinal {ordinal}.")
        dir_entries.append((offset, raw_len, stored_len, frame_crc))
        next_off += raw_len

    if next_off != dir_off:
        raise PackFormatError("Frames do not exactly cover payload section.")

    locations: List[Optional[FrameLocation]] = [None] * count
    sorted_ordinals: List[int] = []
    seen = [False] * count
    prev_id: Optional[bytes] = None
    for i in range(count):
        base = dir_bytes + i * HASH_ENTRY_BYTES
        chunk_id = index_bytes[base : base + 32]
        (ordinal,) = struct.unpack_from("<I", index_bytes, base + 32)
        if prev_id is not None and not (prev_id < chunk_id):
            raise PackFormatError("Hash index is not strictly sorted ascending.")
        if ordinal >= count:
            raise PackFormatError("Frame ordinal outside bounds.")
        if seen[ordinal]:
            raise PackFormatError("Repeated frame ordinal in hash index.")
        seen[ordinal] = True
        sorted_ordinals.append(ordinal)
        offset, raw_len, stored_len, frame_crc = dir_entries[ordinal]
        locations[ordinal] = FrameLocation(
            suite=suite_name,
            chunk_id_hex=chunk_id.hex(),
            ordinal=ordinal,
            offset=offset,
            raw_length=raw_len,
            stored_length=stored_len,
            encoding=RAW_ENCODING,
            crc32c=frame_crc,
        )
        prev_id = chunk_id

    return [loc for loc in locations if loc is not None], sorted_ordinals


def verify_pack_stream(
    stream: BinaryIO,
    limits: ReadLimits,
    expected_pack_id_hex: Optional[str] = None,
    expected_pack_digest_hex: Optional[str] = None,
    expected_blake3_digests: Optional[Dict[str, str]] = None,
) -> VerifiedPack:
    """Verify a provisional P0 raw pack stream independently.

    For `blake3-256-v1`, Python stdlib does not include BLAKE3:
    - if the optional `blake3` module is installed, every chunk is cryptographically hashed;
    - else if `expected_blake3_digests` maps frame ordinal (str) -> hex digest or verifies against
      known index entries cross-checked by a BLAKE3 oracle, we verify CRC32C + exact index match;
    - otherwise we explicitly report `crc32c-only-no-python-blake3` rather than faking a check.
    """
    physical = _stream_length(stream)
    if physical < MINIMUM_PACK_BYTES or physical > limits.max_physical_bytes:
        raise PackFormatError(f"Physical length {physical} outside limits.")

    trailer = _read_at(stream, physical - TRAILER_BYTES, TRAILER_BYTES)
    _parse_trailer(trailer, physical)

    footer = _read_at(stream, physical - (FOOTER_BYTES + TRAILER_BYTES), FOOTER_BYTES)
    count, dir_off, dir_bytes, index_bytes_len = _parse_footer(footer, physical, limits)

    header = _read_at(stream, 0, HEADER_BYTES)
    pack_id_hex, suite_code = _parse_header(header)
    if expected_pack_id_hex is not None and pack_id_hex != expected_pack_id_hex.lower():
        raise PackFormatError("Expected PackId mismatch.")

    index_raw = _read_at(stream, dir_off, index_bytes_len)
    locations, sorted_ordinals = _parse_index(
        index_raw, count, dir_off, dir_bytes, suite_code, limits.max_frame_bytes
    )

    phys_hash = hashlib.sha256()
    phys_hash.update(header)

    blake3_mode = "n/a-sha256"
    if suite_code == SUITE_BLAKE3_256_V1:
        if _blake3_mod is not None:
            blake3_mode = "python-blake3"
        elif expected_blake3_digests is not None:
            blake3_mode = "external-blake3-manifest"
        else:
            blake3_mode = "crc32c-only-no-python-blake3"

    stream.seek(HEADER_BYTES, os.SEEK_SET)
    for loc in locations:
        crc_state = 0xFFFFFFFF
        if suite_code == SUITE_SHA256_V1:
            logical_hash = hashlib.sha256()
        elif suite_code == SUITE_BLAKE3_256_V1 and _blake3_mod is not None:
            logical_hash = _blake3_mod.blake3()
        else:
            logical_hash = None

        remaining = loc.raw_length
        while remaining > 0:
            take = min(READ_WINDOW, remaining)
            buf = _read_exact(stream, take)
            crc_state = crc32c_append(crc_state, buf)
            phys_hash.update(buf)
            if logical_hash is not None:
                logical_hash.update(buf)
            remaining -= take

        if (crc_state ^ 0xFFFFFFFF) != loc.crc32c:
            raise PackFormatError(f"Frame CRC32C mismatch at ordinal {loc.ordinal}.")

        if logical_hash is not None:
            observed_hex = logical_hash.hexdigest()
            if observed_hex != loc.chunk_id_hex:
                raise PackFormatError(f"Frame logical digest mismatch at ordinal {loc.ordinal}.")
        elif suite_code == SUITE_BLAKE3_256_V1 and expected_blake3_digests is not None:
            key = f"{pack_id_hex}:{loc.ordinal}"
            if key not in expected_blake3_digests:
                raise PackFormatError(f"Missing expected BLAKE3 digest for {key}.")
            if expected_blake3_digests[key].lower() != loc.chunk_id_hex:
                raise PackFormatError(f"BLAKE3 manifest mismatch at ordinal {loc.ordinal}.")

    if stream.tell() != dir_off or _stream_length(stream) != physical:
        raise PackFormatError("Source changed during verification.")

    phys_hash.update(index_raw)
    phys_hash.update(footer)
    phys_hash.update(trailer)
    observed_digest = phys_hash.hexdigest()

    if expected_pack_digest_hex is not None and observed_digest != expected_pack_digest_hex.lower():
        raise PackFormatError("Expected PackDigest mismatch.")

    return VerifiedPack(
        pack_id_hex=pack_id_hex,
        pack_digest_hex=observed_digest,
        suite_code=suite_code,
        suite=SUITE_NAMES[suite_code],
        physical_bytes=physical,
        frame_count=count,
        blake3_verification_mode=blake3_mode,
        locations=locations,
        sorted_ordinals=sorted_ordinals,
    )


def verify_pack_file(
    path: str,
    limits: ReadLimits,
    expected_pack_id_hex: Optional[str] = None,
    expected_pack_digest_hex: Optional[str] = None,
    expected_blake3_digests: Optional[Dict[str, str]] = None,
) -> VerifiedPack:
    with open(path, "rb") as fh:
        return verify_pack_stream(
            fh,
            limits,
            expected_pack_id_hex=expected_pack_id_hex,
            expected_pack_digest_hex=expected_pack_digest_hex,
            expected_blake3_digests=expected_blake3_digests,
        )


def rebuild_from_packs(
    paths: List[str],
    limits: ReadLimits,
    max_packs: int,
    max_total_physical_bytes: int,
    max_total_locations: int,
    expected_blake3_digests: Optional[Dict[str, str]] = None,
) -> dict:
    if len(paths) > max_packs:
        raise PackFormatError("Rebuild pack count exceeds limit.")
    seen_paths = set()
    total_phys = 0
    canonical_paths: List[str] = []
    for p in paths:
        cp = os.path.normcase(os.path.abspath(p))
        if cp in seen_paths:
            raise PackFormatError("Repeated candidate path.")
        seen_paths.add(cp)
        size = os.path.getsize(p)
        if size < MINIMUM_PACK_BYTES or size > limits.max_physical_bytes:
            raise PackFormatError("Candidate pack size outside limits.")
        if size > max_total_physical_bytes - total_phys:
            raise PackFormatError("Aggregate rebuild physical byte limit exceeded.")
        total_phys += size
        canonical_paths.append(p)

    seen_ids = set()
    known_lengths: Dict[Tuple[str, str], int] = {}
    packs_out = []
    locations_out = []
    for p in canonical_paths:
        remaining = max_total_locations - len(locations_out)
        if remaining <= 0:
            raise PackFormatError("Aggregate rebuild location limit exceeded.")
        per_limits = ReadLimits(
            max_physical_bytes=limits.max_physical_bytes,
            max_frames=min(limits.max_frames, remaining),
            max_index_bytes=limits.max_index_bytes,
            max_frame_bytes=limits.max_frame_bytes,
        )
        vp = verify_pack_file(p, per_limits, expected_blake3_digests=expected_blake3_digests)
        if vp.pack_id_hex in seen_ids:
            raise PackFormatError("Repeated PackId in rebuild candidate set.")
        seen_ids.add(vp.pack_id_hex)
        packs_out.append(
            {
                "path": p,
                "packId": vp.pack_id_hex,
                "packDigest": vp.pack_digest_hex,
                "suite": vp.suite,
                "physicalBytes": vp.physical_bytes,
                "frameCount": vp.frame_count,
                "blake3Mode": vp.blake3_verification_mode,
            }
        )
        for loc in vp.locations:
            key = (loc.suite, loc.chunk_id_hex)
            if key in known_lengths and known_lengths[key] != loc.raw_length:
                raise PackFormatError("Conflicting raw lengths for one logical key.")
            known_lengths[key] = loc.raw_length
            locations_out.append(
                {
                    "suite": loc.suite,
                    "chunkId": loc.chunk_id_hex,
                    "packId": vp.pack_id_hex,
                    "frameOrdinal": loc.ordinal,
                    "physicalOffset": loc.offset,
                    "rawLength": loc.raw_length,
                    "storedLength": loc.stored_length,
                    "encoding": loc.encoding,
                    "crc32c": loc.crc32c,
                }
            )

    return {
        "format": "provisional-p0-pre-freeze-not-pack-v1",
        "totalPhysicalBytes": total_phys,
        "packs": packs_out,
        "locations": locations_out,
    }


def _main() -> int:
    parser = argparse.ArgumentParser(
        description="Independent stdlib-only verifier for PROVISIONAL P0 raw packs (NOT Pack v1)."
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_verify = sub.add_parser("verify", help="Verify one P0 pack file.")
    p_verify.add_argument("path")
    p_verify.add_argument("--max-physical-bytes", type=int, default=256 * 1024 * 1024)
    p_verify.add_argument("--max-frames", type=int, default=65536)
    p_verify.add_argument("--max-index-bytes", type=int, default=8 * 1024 * 1024)
    p_verify.add_argument("--max-frame-bytes", type=int, default=128 * 1024 * 1024)
    p_verify.add_argument("--expected-pack-id")
    p_verify.add_argument("--expected-pack-digest")
    p_verify.add_argument("--blake3-manifest", help="Optional JSON mapping '<packId>:<ordinal>' -> hex.")

    p_rebuild = sub.add_parser("rebuild", help="Rebuild physical location multiset from explicit P0 packs.")
    p_rebuild.add_argument("paths", nargs="+")
    p_rebuild.add_argument("--max-physical-bytes", type=int, default=256 * 1024 * 1024)
    p_rebuild.add_argument("--max-frames", type=int, default=65536)
    p_rebuild.add_argument("--max-index-bytes", type=int, default=8 * 1024 * 1024)
    p_rebuild.add_argument("--max-frame-bytes", type=int, default=128 * 1024 * 1024)
    p_rebuild.add_argument("--max-packs", type=int, default=1024)
    p_rebuild.add_argument("--max-total-physical-bytes", type=int, default=4 * 1024 * 1024 * 1024)
    p_rebuild.add_argument("--max-total-locations", type=int, default=1_000_000)
    p_rebuild.add_argument("--blake3-manifest")

    p_cross = sub.add_parser("verify-export", help="Verify C# export-cross-lang directory.")
    p_cross.add_argument("dir")

    args = parser.parse_args()

    if args.cmd == "verify":
        b3 = None
        if args.blake3_manifest:
            with open(args.blake3_manifest, "r", encoding="utf-8") as fh:
                b3 = json.load(fh)
        limits = ReadLimits(
            args.max_physical_bytes, args.max_frames, args.max_index_bytes, args.max_frame_bytes
        )
        vp = verify_pack_file(
            args.path,
            limits,
            expected_pack_id_hex=args.expected_pack_id,
            expected_pack_digest_hex=args.expected_pack_digest,
            expected_blake3_digests=b3,
        )
        print(
            json.dumps(
                {
                    "format": "provisional-p0-pre-freeze-not-pack-v1",
                    "packId": vp.pack_id_hex,
                    "packDigest": vp.pack_digest_hex,
                    "suite": vp.suite,
                    "physicalBytes": vp.physical_bytes,
                    "frameCount": vp.frame_count,
                    "blake3Mode": vp.blake3_verification_mode,
                },
                indent=2,
            )
        )
        return 0

    if args.cmd == "rebuild":
        b3 = None
        if args.blake3_manifest:
            with open(args.blake3_manifest, "r", encoding="utf-8") as fh:
                b3 = json.load(fh)
        limits = ReadLimits(
            args.max_physical_bytes, args.max_frames, args.max_index_bytes, args.max_frame_bytes
        )
        out = rebuild_from_packs(
            args.paths,
            limits,
            args.max_packs,
            args.max_total_physical_bytes,
            args.max_total_locations,
            expected_blake3_digests=b3,
        )
        print(json.dumps(out, indent=2))
        return 0

    if args.cmd == "verify-export":
        manifest_path = os.path.join(args.dir, "manifest.json")
        with open(manifest_path, "r", encoding="utf-8") as fh:
            manifest = json.load(fh)
        limits = ReadLimits(256 * 1024 * 1024, 65536, 8 * 1024 * 1024, 128 * 1024 * 1024)
        pack_paths = [os.path.join(args.dir, p["fileName"]) for p in manifest["packs"]]
        b3_map = manifest.get("blake3Digests", {})
        rebuilt = rebuild_from_packs(
            pack_paths, limits, 64, 512 * 1024 * 1024, 100_000, expected_blake3_digests=b3_map
        )
        if rebuilt["totalPhysicalBytes"] != manifest["totalPhysicalBytes"]:
            raise PackFormatError("Cross-language totalPhysicalBytes mismatch.")
        if len(rebuilt["packs"]) != len(manifest["packs"]):
            raise PackFormatError("Cross-language pack count mismatch.")
        for got, exp in zip(rebuilt["packs"], manifest["packs"]):
            if (
                got["packId"] != exp["packId"].lower()
                or got["packDigest"] != exp["packDigest"].lower()
                or got["suite"] != exp["suite"]
                or got["physicalBytes"] != exp["physicalBytes"]
                or got["frameCount"] != exp["frameCount"]
            ):
                raise PackFormatError(f"Cross-language pack descriptor mismatch: {got} vs {exp}")
        got_locs = sorted(
            (
                x["suite"],
                x["chunkId"],
                x["packId"],
                x["frameOrdinal"],
                x["physicalOffset"],
                x["rawLength"],
                x["storedLength"],
                x["encoding"],
                x["crc32c"],
            )
            for x in rebuilt["locations"]
        )
        exp_locs = sorted(
            (
                x["suite"],
                x["chunkId"].lower(),
                x["packId"].lower(),
                x["frameOrdinal"],
                x["physicalOffset"],
                x["rawLength"],
                x["storedLength"],
                x["encoding"],
                x["crc32c"],
            )
            for x in manifest["locations"]
        )
        if got_locs != exp_locs:
            raise PackFormatError("Cross-language rebuilt physical location multiset mismatch.")
        print(
            json.dumps(
                {
                    "status": "PASS",
                    "packsVerified": len(rebuilt["packs"]),
                    "locationsVerified": len(got_locs),
                    "totalPhysicalBytes": rebuilt["totalPhysicalBytes"],
                    "blake3Modes": sorted({p["blake3Mode"] for p in rebuilt["packs"]}),
                },
                indent=2,
            )
        )
        return 0

    return 2


if __name__ == "__main__":
    try:
        sys.exit(_main())
    except PackFormatError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
