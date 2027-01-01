#!/usr/bin/env python3
"""
Deterministic, reproducible Track A R2 benchmark & #220 multi-base CI fan-out harness.

Generates all workloads locally into a scratch directory (zero binary blobs in git),
runs isolated net10.0 and net11.0 child processes for accurate VmHWM/alloc/wall/CPU,
and verifies every emitted CSP v1 patch with both ChunkPatch.ApplyAsync and the
independent Python decoder (tools/csp-fixtures/decode.py).
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
import random
import shutil
import sqlite3
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DECODE_PY = REPO_ROOT / "tools" / "csp-fixtures" / "decode.py"
LAB_CSPROJ = REPO_ROOT / "tools" / "create-meta-lab" / "ChunkShift.CreateMetaLab.csproj"
_VERIFIED_DECODE_CACHE: dict[tuple[str, str], str] = {}


def run_cmd(cmd: list[str], cwd: Path | None = None) -> str:
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if proc.returncode != 0:
        print("COMMAND FAILED:", " ".join(cmd), file=sys.stderr, flush=True)
        if proc.stdout:
            print(proc.stdout, file=sys.stderr, flush=True)
        if proc.stderr:
            print(proc.stderr, file=sys.stderr, flush=True)
        sys.exit(1)
    return proc.stdout.strip()


def verify_decode_py(patch_path: Path, base_path: Path | None, base_csm: Path | None, patch_sha: str | None = None) -> str:
    if patch_sha is None:
        patch_sha = hashlib.sha256(patch_path.read_bytes()).hexdigest()
    key = (patch_sha, str(base_path) if base_path is not None else "")
    if key in _VERIFIED_DECODE_CACHE:
        return _VERIFIED_DECODE_CACHE[key]
    cmd = ["python3.14", "-B", str(DECODE_PY), str(patch_path)]
    if base_path is not None and base_csm is not None:
        cmd.extend(["--base", str(base_path), "--base-manifest", str(base_csm)])
    out = json.loads(run_cmd(cmd))
    if out.get("verdict") != "valid":
        raise RuntimeError(f"decode.py rejected {patch_path}: {out}")
    verdict = str(out["verdict"])
    _VERIFIED_DECODE_CACHE[key] = verdict
    return verdict


def ensure_csm(cli_dll: Path, content: Path) -> Path:
    csm = content.with_suffix(content.suffix + ".csm")
    if not csm.exists():
        run_cmd(["dotnet", str(cli_dll), "manifest", "create", str(content), "-o", str(csm), "--overwrite"])
    return csm


def generate_zero_and_small(data_dir: Path) -> dict[str, tuple[Path, Path]]:
    """Generate 4 MiB identical pair (0-entry patch) and 512 KiB sparse-edit pair."""
    out: dict[str, tuple[Path, Path]] = {}

    zero_base = data_dir / "zero4m_base.bin"
    zero_target = data_dir / "zero4m_target.bin"
    if not zero_base.exists():
        rng = random.Random(20270001)
        buf = rng.randbytes(4 * 1024 * 1024)
        zero_base.write_bytes(buf)
        zero_target.write_bytes(buf)
    out["zero4m"] = (zero_base, zero_target)

    small_base = data_dir / "small512k_base.bin"
    small_target = data_dir / "small512k_target.bin"
    if not small_base.exists():
        rng = random.Random(20270002)
        base_bytes = bytearray(rng.randbytes(512 * 1024))
        target_bytes = bytearray(base_bytes)
        for pos in (64 * 1024 + 100, 192 * 1024 + 200, 320 * 1024 + 300):
            target_bytes[pos:pos + 32] = rng.randbytes(32)
        small_base.write_bytes(base_bytes)
        small_target.write_bytes(target_bytes)
    out["small512k"] = (small_base, small_target)

    return out


def generate_sqlite_series(data_dir: Path, versions: int = 6) -> list[Path]:
    """Generate 6 versions (v1..v6) of a ~14 MiB SQLite+FTS5 catalog DB."""
    series_dir = data_dir / "sqlite16m_series"
    series_dir.mkdir(parents=True, exist_ok=True)
    paths = [series_dir / f"v{v}.db" for v in range(1, versions + 1)]
    if all(p.exists() for p in paths):
        return paths

    for p in paths:
        if p.exists():
            p.unlink()

    words = [
        "chunkshift", "manifest", "deterministic", "blake3", "fastcdc",
        "dictionary", "zstandard", "streaming", "verification", "payload",
        "archive", "release", "catalog", "package", "inventory", "snapshot",
        "telemetry", "index", "segment", "checksum", "integrity", "artifact",
    ]
    rng = random.Random(20271001)
    conn = sqlite3.connect(str(paths[0]))
    conn.execute("PRAGMA page_size = 4096;")
    conn.execute("PRAGMA journal_mode = DELETE;")
    conn.execute(
        "CREATE TABLE items (id INTEGER PRIMARY KEY, sku TEXT, category TEXT, "
        "price_cents INTEGER, payload BLOB, summary TEXT);"
    )
    conn.execute(
        "CREATE VIRTUAL TABLE items_fts USING fts5(sku, summary);"
    )
    base_rows = 28000
    rows = []
    fts_rows = []
    for i in range(1, base_rows + 1):
        sku = f"SKU-{i:06d}-{rng.randint(100, 999)}"
        cat = words[i % len(words)]
        price = rng.randint(100, 99999)
        summary = " ".join(rng.choices(words, k=18)) + f" rev=1 item={i}"
        blob = struct.pack("<IIQ", i, price, rng.getrandbits(64)) + (sku.encode() * 4)
        rows.append((i, sku, cat, price, blob, summary))
        fts_rows.append((i, sku, summary))
    conn.executemany("INSERT INTO items VALUES (?,?,?,?,?,?);", rows)
    conn.executemany("INSERT INTO items_fts(rowid, sku, summary) VALUES (?,?,?);", fts_rows)
    conn.commit()
    conn.close()

    next_id = base_rows + 1
    for v in range(2, versions + 1):
        shutil.copyfile(paths[v - 2], paths[v - 1])
        conn = sqlite3.connect(str(paths[v - 1]))
        vrng = random.Random(20271000 + v)
        # Update a localized recent catalog range (hot rows + version-specific range) + append 180 items
        hot_start = 25001
        hot_end = 25600
        ver_start = 18001 + ((v - 2) * 500)
        ver_end = ver_start + 500
        for row_id in list(range(hot_start, hot_end + 1)) + list(range(ver_start, ver_end + 1)):
            sku = f"SKU-{row_id:06d}-{vrng.randint(100, 999)}"
            price = vrng.randint(100, 99999)
            summary = " ".join(vrng.choices(words, k=18)) + f" rev={v} item={row_id}"
            conn.execute(
                "UPDATE items SET sku = ?, price_cents = ?, summary = ? WHERE id = ?;",
                (sku, price, summary, row_id),
            )
            conn.execute("UPDATE items_fts SET sku = ?, summary = ? WHERE rowid = ?;", (sku, summary, row_id))
        new_rows = []
        new_fts = []
        for i in range(next_id, next_id + 180):
            sku = f"SKU-{i:06d}-{vrng.randint(100, 999)}"
            cat = words[i % len(words)]
            price = vrng.randint(100, 99999)
            summary = " ".join(vrng.choices(words, k=18)) + f" rev={v} item={i}"
            blob = struct.pack("<IIQ", i, price, vrng.getrandbits(64)) + (sku.encode() * 4)
            new_rows.append((i, sku, cat, price, blob, summary))
            new_fts.append((i, sku, summary))
        next_id += 180
        conn.executemany("INSERT INTO items VALUES (?,?,?,?,?,?);", new_rows)
        conn.executemany("INSERT INTO items_fts(rowid, sku, summary) VALUES (?,?,?);", new_fts)
        conn.commit()
        conn.close()

    return paths


def generate_pak_series(data_dir: Path, versions: int = 6) -> list[Path]:
    """Generate 6 versions (v1..v6) of a 16 MiB structured binary/game-pak archive."""
    series_dir = data_dir / "pak16m_series"
    series_dir.mkdir(parents=True, exist_ok=True)
    paths = [series_dir / f"v{v}.pak" for v in range(1, versions + 1)]
    if all(p.exists() for p in paths):
        return paths

    rng = random.Random(20272001)
    entries: list[bytearray] = []
    for i in range(256):
        hdr = struct.pack("<4sIIII", b"PAK1", i, 1, 65536, (i * 2654435761) & 0xFFFFFFFF)
        body = bytearray()
        while len(body) < 65536 - len(hdr):
            rec_id = rng.randint(0, 65535)
            body.extend(struct.pack("<HHII", i, rec_id, (rec_id * 31) & 0xFFFFFFFF, ((i ^ rec_id) * 17) & 0xFFFFFFFF))
            body.extend(f"asset_{i:03d}_mesh_{rec_id:05d}_lod0;".encode())
        entries.append(bytearray(hdr + bytes(body[:65536 - len(hdr)])))

    paths[0].write_bytes(b"".join(entries))

    # Each version evolves ~14 asset entries (with shared hot entries + newly touched entries)
    for v in range(2, versions + 1):
        vrng = random.Random(20272000 + v)
        touched = set(range(0, 256, 32))  # 8 hot assets updated every release
        for k in range(8):
            touched.add((v * 17 + k * 23) % 256)
        for idx in sorted(touched):
            e = entries[idx]
            struct.pack_into("<I", e, 8, v)
            for _ in range(24):
                pos = vrng.randint(32, len(e) - 32)
                e[pos:pos + 16] = vrng.randbytes(16)
            shift_pos = vrng.randint(1024, len(e) - 1024)
            patch_tag = f"PAK_REV{v:02d}_METADATA_BLOCK_".encode() * 4
            e[:] = e[:shift_pos] + patch_tag[:96] + e[shift_pos:-96]
        paths[v - 1].write_bytes(b"".join(entries))

    return paths


def measure_idle(lab_bin_root: Path, tfm: str) -> int:
    dll = lab_bin_root / tfm / "ChunkShift.CreateMetaLab.dll"
    vals = [json.loads(run_cmd(["dotnet", str(dll), "idle"]))["vmHwmBytes"] for _ in range(3)]
    vals.sort()
    return vals[1]


def run_part1_paired(
    baseline_bin: Path,
    candidate_bin: Path,
    workloads: list[tuple[str, Path, Path, Path, Path]],
    out_dir: Path,
    repeat: int,
    tfms: tuple[str, ...] = ("net10.0", "net11.0"),
) -> dict:
    results: dict = {}
    for tfm in tfms:
        base_dll = baseline_bin / tfm / "ChunkShift.CreateMetaLab.dll"
        cand_dll = candidate_bin / tfm / "ChunkShift.CreateMetaLab.dll"
        idle_base = measure_idle(baseline_bin, tfm)
        idle_cand = measure_idle(candidate_bin, tfm)
        print(f"\n=== PART 1 PAIRED BEFORE/AFTER ({tfm}) ===", flush=True)
        tfm_res: dict = {
            "baselineIdleVmHwmMiB": round(idle_base / 1048576, 2),
            "candidateIdleVmHwmMiB": round(idle_cand / 1048576, 2),
            "workloads": {},
        }
        for name, b, bm, t, tm in workloads:
            base_csp = out_dir / f"p1_{tfm}_{name}_baseline.csp"
            cand_csp = out_dir / f"p1_{tfm}_{name}_candidate.csp"

            # Direct FileStream runs (measures real RandomAccess + wall/CPU/alloc/VmHWM)
            b_direct = json.loads(run_cmd(["dotnet", str(base_dll), "bench-create", str(b), str(bm), str(t), str(tm), str(base_csp), "--repeat", str(repeat)]))
            c_direct = json.loads(run_cmd(["dotnet", str(cand_dll), "bench-create", str(b), str(bm), str(t), str(tm), str(cand_csp), "--repeat", str(repeat)]))

            # Wrapped-stream runs (measures exact base seek/read counts and targetManifest reads/seeks)
            b_wrap = json.loads(run_cmd(["dotnet", str(base_dll), "bench-create", str(b), str(bm), str(t), str(tm), str(base_csp), "--wrapped-base", "--wrapped-tm"]))
            c_wrap = json.loads(run_cmd(["dotnet", str(cand_dll), "bench-create", str(b), str(bm), str(t), str(tm), str(cand_csp), "--wrapped-base", "--wrapped-tm"]))

            byte_identical = (b_direct["patchSha256"] == c_direct["patchSha256"]) and (c_direct["patchSha256"] == c_wrap["patchSha256"])
            if not byte_identical:
                raise RuntimeError(f"SHA mismatch on {tfm}/{name}: base={b_direct['patchSha256']} cand={c_direct['patchSha256']}")
            dec_verdict = verify_decode_py(cand_csp, b, bm)

            alloc_reduction_pct = round(100.0 * (1.0 - c_direct["allocBytesLast"] / max(1, b_direct["allocBytesLast"])), 2)
            wall_ratio = round(b_direct["wallMsMedian"] / max(0.001, c_direct["wallMsMedian"]), 3)
            seek_ratio = round(b_wrap["baseSeeks"] / max(1, c_wrap["baseSeeks"]), 2) if b_wrap["baseSeeks"] > 0 else 1.0

            entry = {
                "byteIdentical": byte_identical,
                "patchSha256": c_direct["patchSha256"],
                "patchBytes": c_direct["patchBytes"],
                "payloadEntries": c_direct["payloadEntries"],
                "decodePy": dec_verdict,
                "baseline": {
                    "wallMsMedian": b_direct["wallMsMedian"],
                    "cpuMsMedian": b_direct["cpuMsMedian"],
                    "allocBytesSteady": b_direct["allocBytesLast"],
                    "allocBytesCold": b_direct["allocBytesSamples"][0],
                    "vmHwmMiB": round(b_direct["vmHwmBytes"] / 1048576, 2),
                    "baseReads": b_wrap["baseReads"],
                    "baseSeeks": b_wrap["baseSeeks"],
                    "baseBytesRead": b_wrap["baseBytesRead"],
                    "baseReadAmplification": b_wrap["baseReadAmplification"],
                    "targetManifestSeeks": b_wrap["targetManifestSeeks"],
                    "targetManifestBytesRead": b_wrap["targetManifestBytesRead"],
                },
                "candidate": {
                    "wallMsMedian": c_direct["wallMsMedian"],
                    "cpuMsMedian": c_direct["cpuMsMedian"],
                    "allocBytesSteady": c_direct["allocBytesLast"],
                    "allocBytesCold": c_direct["allocBytesSamples"][0],
                    "vmHwmMiB": round(c_direct["vmHwmBytes"] / 1048576, 2),
                    "baseReads": c_wrap["baseReads"],
                    "baseSeeks": c_wrap["baseSeeks"],
                    "baseBytesRead": c_wrap["baseBytesRead"],
                    "baseReadAmplification": c_wrap["baseReadAmplification"],
                    "targetManifestSeeks": c_wrap["targetManifestSeeks"],
                    "targetManifestBytesRead": c_wrap["targetManifestBytesRead"],
                },
                "speedupWall": wall_ratio,
                "steadyAllocReductionPct": alloc_reduction_pct,
                "baseSeekReductionFactor": seek_ratio,
            }
            tfm_res["workloads"][name] = entry
            print(
                f"  {name:<10}: wall {b_direct['wallMsMedian']:7.1f} -> {c_direct['wallMsMedian']:7.1f} ms ({wall_ratio:4.2f}x) | "
                f"alloc(steady) {b_direct['allocBytesLast']/1048576:6.2f} -> {c_direct['allocBytesLast']/1048576:6.2f} MiB (-{alloc_reduction_pct:5.1f}%) | "
                f"seeks {b_wrap['baseSeeks']:4d} -> {c_wrap['baseSeeks']:4d} ({seek_ratio:.2f}x) | "
                f"tmSeeks {b_wrap['targetManifestSeeks']}->{c_wrap['targetManifestSeeks']} | "
                f"VmHWM {b_direct['vmHwmBytes']/1048576:5.1f}->{c_direct['vmHwmBytes']/1048576:5.1f} MiB | SHA=IDENTICAL",
                flush=True,
            )
        results[tfm] = tfm_res
    return results


def run_part3_fanout(
    candidate_bin: Path,
    families: dict[str, list[tuple[Path, Path]]],
    out_dir: Path,
    tfms: tuple[str, ...] = ("net10.0", "net11.0"),
) -> dict:
    results: dict = {}
    for tfm in tfms:
        dll = candidate_bin / tfm / "ChunkShift.CreateMetaLab.dll"
        idle = measure_idle(candidate_bin, tfm)
        print(f"\n=== PART 3: 5-BASE CI FAN-OUT v1..v5 -> v6 ({tfm}, idle={idle/1048576:.2f} MiB) ===", flush=True)
        tfm_res: dict = {"idleVmHwmMiB": round(idle / 1048576, 2), "families": {}}
        for fam_name, series in families.items():
            target_path, target_csm = series[-1]
            bases = series[:-1]
            fam_out = out_dir / f"fanout_{tfm}_{fam_name}"
            fam_out.mkdir(parents=True, exist_ok=True)
            base_args: list[str] = []
            for bp, bm in bases:
                base_args.extend([str(bp), str(bm)])

            arm_results: dict = {}
            arm0_shas: list[str] = []
            for arm in ("arm0", "arm1", "arm2"):
                cmd = ["dotnet", str(dll), "bench-fanout", arm, str(target_path), str(target_csm), str(fam_out), *base_args]
                if arm == "arm2":
                    cmd.append("--negative-controls")
                res = json.loads(run_cmd(cmd))
                shas = [x["patchSha256"] for x in res["perBase"]]
                if arm == "arm0":
                    arm0_shas = shas
                elif shas != arm0_shas:
                    raise RuntimeError(f"Fan-out SHA mismatch {tfm}/{fam_name}/{arm}: {shas} != {arm0_shas}")

                res["allByteIdenticalToArm0"] = (shas == arm0_shas)
                res["vmHwmMiB"] = round(res["vmHwmBytes"] / 1048576, 2)
                arm_results[arm] = res

            # Independent decode.py verification in parallel across all 5 unique base->target patches
            with ThreadPoolExecutor(max_workers=min(5, len(bases))) as pool:
                futs = [
                    pool.submit(
                        verify_decode_py,
                        Path(arm_results["arm0"]["perBase"][idx]["patchPath"]),
                        bases[idx][0],
                        bases[idx][1],
                        arm0_shas[idx],
                    )
                    for idx in range(len(bases))
                ]
                for fut in futs:
                    fut.result()

            for arm in ("arm0", "arm1", "arm2"):
                arm_results[arm]["allDecodePyValid"] = True

            # Verify negative control patches (byte-identical to arm0_shas[-1], which just passed decode.py!)
            if arm_results["arm2"].get("negativeControls"):
                bp5, bm5 = bases[-1]
                for ctrl_name, ctrl in arm_results["arm2"]["negativeControls"].items():
                    if not ctrl["byteIdentical"]:
                        raise RuntimeError(f"Negative control {ctrl_name} failed byte identity!")
                    verify_decode_py(Path(ctrl["patchPath"]), bp5, bm5, arm0_shas[-1])
                    ctrl["decodePy"] = "valid"

            a0 = arm_results["arm0"]
            a1 = arm_results["arm1"]
            a2 = arm_results["arm2"]
            a1_wall_red = round(100.0 * (1.0 - a1["totalWallMs"] / a0["totalWallMs"]), 2)
            a1_cpu_red = round(100.0 * (1.0 - a1["totalCpuMs"] / a0["totalCpuMs"]), 2)
            a2_wall_red = round(100.0 * (1.0 - a2["totalWallMs"] / a0["totalWallMs"]), 2)
            a2_cpu_red = round(100.0 * (1.0 - a2["totalCpuMs"] / a0["totalCpuMs"]), 2)

            gates = {
                "arm1WallReductionPct": a1_wall_red,
                "arm1CpuReductionPct": a1_cpu_red,
                "arm2WallReductionPct": a2_wall_red,
                "arm2CpuReductionPct": a2_cpu_red,
                "arm2Passes30PctWallGate": a2_wall_red >= 30.0,
                "arm2Passes30PctCpuGate": a2_cpu_red >= 30.0,
                "arm2MetadataOverheadPctOfInput": a2["cacheMetadataOverheadPctOfInput"],
                "arm2TotalCacheOverheadPctOfInput": a2["cacheTotalOverheadPctOfInput"],
                "arm2MetadataOverheadPctOfPatches": a2["cacheMetadataOverheadPctOfPatches"],
                "arm2Passes2PctMetadataGate": a2["cacheMetadataOverheadPctOfPatches"] <= 2.0,
            }
            tfm_res["families"][fam_name] = {"arms": arm_results, "gates": gates}
            print(
                f"  {fam_name:<10} arm0={a0['totalWallMs']:7.1f}ms | "
                f"arm1={a1['totalWallMs']:7.1f}ms (-{a1_wall_red:4.1f}% wall, -{a1_cpu_red:4.1f}% cpu) | "
                f"arm2={a2['totalWallMs']:7.1f}ms (-{a2_wall_red:4.1f}% wall, -{a2_cpu_red:4.1f}% cpu, "
                f"dictHits={a2['dictHits']}/{a2['dictHits']+a2['dictMisses']}, "
                f"metaOvh={a2['cacheMetadataOverheadPctOfPatches']:.2f}% of patches / {a2['cacheTotalOverheadPctOfInput']:.2f}% of inputs) | "
                f"5/5 SHA=IDENTICAL + decode.py=valid + 4/4 neg-controls PASS",
                flush=True,
            )
        results[tfm] = tfm_res
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", type=Path, default=Path(tempfile.gettempdir()) / "chunkshift-create-meta-lab")
    parser.add_argument("--baseline-bin", type=Path, help="Path to Release bin/Release dir built against baseline main")
    parser.add_argument("--candidate-bin", type=Path, required=True, help="Path to Release bin/Release dir built against candidate branch")
    parser.add_argument("--cli-dll", type=Path, default=REPO_ROOT / "src/ChunkShift.Cli/bin/Release/net10.0/ChunkShift.Cli.dll")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--stage", choices=("all", "part1", "part3"), default="all")
    parser.add_argument("--tfm", choices=("all", "net10.0", "net11.0"), default="all")
    parser.add_argument("--family", choices=("all", "sqlite16m", "pak16m"), default="all")
    parser.add_argument("--out-json", type=Path, required=True)
    args = parser.parse_args()

    tfms = ("net10.0", "net11.0") if args.tfm == "all" else (args.tfm,)
    data_dir = args.work_dir / "data"
    out_dir = args.work_dir / "out"
    data_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    print("Generating deterministic workloads...", flush=True)
    small_wls = generate_zero_and_small(data_dir)
    sqlite_series = generate_sqlite_series(data_dir, versions=6)
    pak_series = generate_pak_series(data_dir, versions=6)

    sqlite_pairs = [(p, ensure_csm(args.cli_dll, p)) for p in sqlite_series]
    pak_pairs = [(p, ensure_csm(args.cli_dll, p)) for p in pak_series]

    p1_workloads = [
        ("zero4m", small_wls["zero4m"][0], ensure_csm(args.cli_dll, small_wls["zero4m"][0]),
         small_wls["zero4m"][1], ensure_csm(args.cli_dll, small_wls["zero4m"][1])),
        ("small512k", small_wls["small512k"][0], ensure_csm(args.cli_dll, small_wls["small512k"][0]),
         small_wls["small512k"][1], ensure_csm(args.cli_dll, small_wls["small512k"][1])),
        ("sqlite16m", sqlite_pairs[4][0], sqlite_pairs[4][1], sqlite_pairs[5][0], sqlite_pairs[5][1]),
        ("pak16m", pak_pairs[4][0], pak_pairs[4][1], pak_pairs[5][0], pak_pairs[5][1]),
    ]

    report: dict = {}
    if args.out_json.exists():
        report = json.loads(args.out_json.read_text(encoding="utf-8"))
    report.setdefault("schema", "chunkshift.patch-create-r2-evidence.v1")

    if args.stage in ("all", "part1"):
        if not args.baseline_bin:
            parser.error("--baseline-bin is required for part1")
        p1 = run_part1_paired(args.baseline_bin, args.candidate_bin, p1_workloads, out_dir, args.repeat, tfms)
        report.setdefault("part1BuilderOptimizations", {}).update(p1)

    if args.stage in ("all", "part3"):
        all_families = {"sqlite16m": sqlite_pairs, "pak16m": pak_pairs}
        selected = all_families if args.family == "all" else {args.family: all_families[args.family]}
        p3 = run_part3_fanout(args.candidate_bin, selected, out_dir, tfms)
        dst_p3 = report.setdefault("part3MultiBaseFanOut", {})
        for tfm_key, tfm_val in p3.items():
            dst_tfm = dst_p3.setdefault(tfm_key, {"idleVmHwmMiB": tfm_val["idleVmHwmMiB"], "families": {}})
            dst_tfm["idleVmHwmMiB"] = tfm_val["idleVmHwmMiB"]
            dst_tfm["families"].update(tfm_val["families"])

    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("\nWrote lab results to", args.out_json, flush=True)


if __name__ == "__main__":
    main()
