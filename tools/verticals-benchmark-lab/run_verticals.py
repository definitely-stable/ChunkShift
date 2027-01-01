#!/usr/bin/env python3
"""End-to-end orchestrator for ChunkShift R1 (PATCH-CORPUS-001) across 4 applied verticals.

Generates deterministic corpora in a temporary work directory, invokes the C#
`ChunkShift.VerticalsLab` runner (public `ChunkShift` + `ChunkShift.Patching` APIs),
runs independent `tools/csp-fixtures/decode.py` conformance spot-checks, cleans up
temporary artifacts, and writes a compact machine-readable JSON evidence record.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import platform
import re
import shutil
import sqlite3
import statistics
import subprocess
import sys
import time
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent
DECODE_PY = REPO_ROOT / "tools/csp-fixtures/decode.py"
DEFAULT_OUTPUT = REPO_ROOT / "benchmarks/experiments/patch-corpus-001-verticals-20270101.json"

sys.path.insert(0, str(SCRIPT_DIR))
import generators as gen  # noqa: E402


def log(msg: str) -> None:
    ts = dt.datetime.now(dt.timezone.utc).strftime("%H:%M:%S")
    print(f"[{ts}] {msg}", file=sys.stderr, flush=True)


def run_cmd(cmd: list[str], *, cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        text=True,
        capture_output=True,
        check=check,
    )


def lab_cmd(tfm: str, *args: str) -> list[str]:
    dll = SCRIPT_DIR / "bin" / "Release" / tfm / "ChunkShift.VerticalsLab.dll"
    if not dll.exists():
        raise FileNotFoundError(
            f"Built VerticalsLab assembly not found at {dll}. "
            f"Run: dotnet build tools/verticals-benchmark-lab/ChunkShift.VerticalsLab.csproj -c Release"
        )
    return ["dotnet", str(dll), *args]


def run_lab_json(tfm: str, *args: str) -> dict:
    cmd = lab_cmd(tfm, *args)
    proc = subprocess.run(cmd, text=True, capture_output=True)
    if proc.returncode != 0:
        raise RuntimeError(
            f"VerticalsLab ({tfm}) failed (rc={proc.returncode}): {' '.join(args)}\n"
            f"STDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}"
        )
    # stdout must contain a single compact JSON object
    out = proc.stdout.strip()
    try:
        return json.loads(out)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"Failed to parse JSON from VerticalsLab ({tfm}) {' '.join(args)}: {exc}\nSTDOUT:\n{out}\nSTDERR:\n{proc.stderr}"
        ) from exc


def collect_provenance(scale_mib: int, v2_size_mib: int) -> dict[str, object]:
    git_sha = run_cmd(["git", "rev-parse", "HEAD"], cwd=REPO_ROOT).stdout.strip()
    git_short = git_sha[:7]
    git_branch = run_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=REPO_ROOT).stdout.strip()
    git_dirty = bool(run_cmd(["git", "status", "--porcelain"], cwd=REPO_ROOT).stdout.strip())
    date_compact = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d")

    cpu_model = "unknown"
    try:
        for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            if line.lower().startswith("model name"):
                cpu_model = line.split(":", 1)[1].strip()
                break
    except OSError:
        pass

    mem_total_kib = 0
    mem_avail_kib = 0
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal:"):
                mem_total_kib = int(line.split()[1])
            elif line.startswith("MemAvailable:"):
                mem_avail_kib = int(line.split()[1])
    except OSError:
        pass

    sdks = [s.strip() for s in run_cmd(["dotnet", "--list-sdks"], cwd=REPO_ROOT).stdout.splitlines() if s.strip()]
    runtimes = [
        r.strip()
        for r in run_cmd(["dotnet", "--list-runtimes"], cwd=REPO_ROOT).stdout.splitlines()
        if "Microsoft.NETCore.App" in r
    ]

    pkg_props = (REPO_ROOT / "Directory.Packages.props").read_text(encoding="utf-8")
    blake3_ver = m.group(1) if (m := re.search(r'Include="Blake3"\s+Version="([^"]+)"', pkg_props)) else "unknown"
    zstd_ver = m.group(1) if (m := re.search(r'Include="ZstdSharp\.Port"\s+Version="([^"]+)"', pkg_props)) else "unknown"

    du = shutil.disk_usage("/")
    return {
        "experimentId": "PATCH-CORPUS-001",
        "runId": f"PATCH-CORPUS-001/RUN-{date_compact}-001-{git_short}-linux-x64",
        "evidenceId": f"PATCH-CORPUS-001-EVIDENCE-{date_compact}-001",
        "timestampUtc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "git": {
            "commit": git_sha,
            "shortCommit": git_short,
            "branch": git_branch,
            "dirty": git_dirty,
        },
        "host": {
            "os": platform.platform(),
            "kernel": platform.release(),
            "arch": platform.machine(),
            "cpuModel": cpu_model,
            "logicalCpus": os.cpu_count(),
            "ramTotalMiB": round(mem_total_kib / 1024, 1),
            "ramAvailableMiB": round(mem_avail_kib / 1024, 1),
            "diskFreeGiB": round(du.free / (1024**3), 2),
        },
        "toolchain": {
            "dotnetSdks": sdks,
            "dotnetRuntimes": runtimes,
            "pythonVersion": platform.python_version(),
            "sqliteVersion": sqlite3.sqlite_version,
            "sqliteFts5": True,
            "liblz4VersionNumber": gen.get_lz4().version_number,
            "blake3PackageVersion": blake3_ver,
            "zstdSharpPackageVersion": zstd_ver,
        },
        "chunkShift": {
            "profileId": "fastcdc.gear.chunkshift.v1.64k",
            "profileFingerprint": "054e6ced561558147f9c35dc66c64142fd4562d21132f0dc51e00544c04200a0",
            "hashSuiteId": "chunkshift.blake3-256.v1",
            "encoderPolicy": "CspEncoderPolicy.Default",
            "generatorVersion": gen.GENERATOR_VERSION,
            "scaleMiB": scale_mib,
            "v2SizeMiB": v2_size_mib,
            "seeds": gen.SEEDS,
        },
        "provenance": "deterministic, procedurally generated, spec-accurate binary containers (no upstream proprietary binaries)",
        "reproductionCommands": [
            "dotnet build tools/verticals-benchmark-lab/ChunkShift.VerticalsLab.csproj -c Release",
            "python3 tools/verticals-benchmark-lab/generators.py --self-test",
            f"python3 tools/verticals-benchmark-lab/run_verticals.py --verticals all --output {DEFAULT_OUTPUT.relative_to(REPO_ROOT)}",
        ],
    }


def measure_idle_baselines() -> dict[str, dict[str, object]]:
    baselines: dict[str, dict[str, object]] = {}
    for tfm in ("net11.0", "net10.0"):
        samples = []
        for _ in range(3):
            r = run_lab_json(tfm, "idle")
            samples.append(int(r["vmHwmBytes"]))
        med = int(statistics.median(samples))
        baselines[tfm] = {
            "samplesBytes": samples,
            "medianVmHwmBytes": med,
            "medianVmHwmMiB": round(med / (1024 * 1024), 2),
        }
        log(f"Idle RSS baseline ({tfm}): median={med / (1024 * 1024):.2f} MiB (samples={samples})")
    return baselines


def run_decode_py_full(patch: Path, base_csm: Path, base_file: Path, expected_sha256: str) -> dict[str, object]:
    """Run independent tools/csp-fixtures/decode.py full apply and verify verdict == 'valid' + SHA-256."""
    t0 = time.perf_counter()
    proc = run_cmd(
        [sys.executable, str(DECODE_PY), str(patch), "--base-manifest", str(base_csm), "--base", str(base_file)],
        cwd=REPO_ROOT,
        check=True,
    )
    dt_s = round(time.perf_counter() - t0, 3)
    verdict = json.loads(proc.stdout.strip())
    ok = verdict.get("verdict") == "valid" and verdict.get("outputSha256") == expected_sha256
    if not ok:
        raise RuntimeError(f"decode.py full verification failed for {patch}: {verdict} (expected sha256={expected_sha256})")
    return {
        "mode": "full-apply",
        "verdict": verdict["verdict"],
        "outputSha256": verdict["outputSha256"],
        "matchesTargetSha256": True,
        "elapsedSec": dt_s,
    }


def run_decode_py_structure(patch: Path, expected_content_length: int) -> dict[str, object]:
    """Verify CSP structure, all CRCs, embedded CSM (incl. 64-bit TotalContentLength), BASE, and FileDigest."""
    t0 = time.perf_counter()
    # Import decode.py directly in a subprocess to check embedded CSM TotalContentLength + run decode() without base
    code = (
        "import json, sys; from pathlib import Path; "
        f"sys.path.insert(0, {str(DECODE_PY.parent)!r}); "
        "import decode as d; "
        f"raw = Path({str(patch)!r}).read_bytes(); "
        "layout = d._parse_structure(raw, d.DEFAULT_MAX_PAYLOAD_ENTRIES); "
        "_, at, ln = layout.tcsm; "
        "target, records = d._read_manifest(raw[at:at+ln], 'embedded'); "
        "verdict = d.decode(raw, None, None, d.DEFAULT_MAX_PAYLOAD_ENTRIES); "
        "print(json.dumps({"
        "'verdict': verdict, "
        "'targetContentLength': target['contentLength'], "
        "'targetChunkCount': target['chunkCount'], "
        "'targetManifestId': target['manifestId'], "
        "'expectedBase': layout.expected_base.hex() if layout.expected_base else None, "
        "'payloadEntries': len(layout.entries), "
        "'physicalLength': len(raw)"
        "}))"
    )
    proc = run_cmd([sys.executable, "-c", code], cwd=REPO_ROOT, check=True)
    dt_s = round(time.perf_counter() - t0, 3)
    res = json.loads(proc.stdout.strip())
    v = res["verdict"]
    # For a base-dependent patch without --base, decode.py verifies A (structure/CRCs), B (embedded CSM),
    # C (patch FileDigest), D (payload entries vs target manifest) and stops at E with BaseMismatch only!
    # For a self-contained patch (100% replaced), verdict is directly "valid".
    is_base_ok = (
        v.get("verdict") == "valid"
        or (v.get("verdict") == "verification" and v.get("failures") == ["BaseMismatch"])
    )
    if not is_base_ok or int(res["targetContentLength"]) != expected_content_length:
        raise RuntimeError(f"decode.py structure verification failed for {patch}: {res} (expected len={expected_content_length})")
    return {
        "mode": "structure-crc-tcsm-filedigest",
        "stepsVerified": ["A:structure+CRCs", "B:embedded-TCSM", "C:FileDigest", "D:payload-index", "E:BASE-present"],
        "rawVerdictWithoutBase": v.get("verdict"),
        "targetContentLength": res["targetContentLength"],
        "exceedsInt32Max": int(res["targetContentLength"]) > 2_147_483_647,
        "targetChunkCount": res["targetChunkCount"],
        "payloadEntries": res["payloadEntries"],
        "physicalLength": res["physicalLength"],
        "passed": True,
        "elapsedSec": dt_s,
    }


def _clean_dir(d: Path) -> None:
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# Vertical 1: Game Containers (8 scenarios)
# ---------------------------------------------------------------------------

def run_vertical_1(work_root: Path, scale_mib: int, keep_samples_dir: Path) -> list[dict[str, object]]:
    log(f"=== Vertical 1: Game Containers ({scale_mib} MiB logical payload, 8 scenarios) ===")
    v1_dir = work_root / "v1"
    _clean_dir(v1_dir)
    assets_v1 = gen.build_game_assets(scale_mib=scale_mib, variant="v1")
    assets_v2 = gen.build_game_assets(scale_mib=scale_mib, variant="v2")

    specs = [
        ("v1-godot-pck-shifted", "godot_pck", {"alignment": 32, "stable_append_order": False}, "Godot PCK v2 (align=32, alphabetical, shifted offsets)", True),
        ("v1-godot-pck-aligned", "godot_pck", {"alignment": 65536, "stable_append_order": True}, "Godot PCK v2 (align=64 KiB, stable-first + appended DLC)", False),
        ("v1-unityfs-uncompressed", "unityfs", {"mode": "uncompressed"}, "UnityFS v7 Uncompressed (flags=0x40)", False),
        ("v1-unityfs-lz4-shifted", "unityfs", {"mode": "lz4-shifted"}, "UnityFS v7 LZ4 128 KiB ChunkBasedCompression (contiguous CAB, shifted pitfall)", False),
        ("v1-unityfs-lz4-aligned", "unityfs", {"mode": "lz4-aligned"}, "UnityFS v7 LZ4 128 KiB ChunkBasedCompression (128 KiB aligned, stable-first)", True),
        ("v1-unityfs-lzma-solid", "unityfs", {"mode": "lzma-solid"}, "UnityFS v7 LZMA solid single-stream (flags=0x41, negative boundary)", False),
        ("v1-unreal-pak-uncompressed", "unreal_pak", {"per_asset_zstd": False}, "Unencrypted Unreal PAK v8 (4 KiB aligned, uncompressed, shifted)", False),
        ("v1-unreal-pak-zstd-per-asset", "unreal_pak", {"per_asset_zstd": True}, "Unencrypted Unreal PAK v8 (independent per-asset 64 KiB zstd blocks)", False),
    ]

    results = []
    for sid, kind, kwargs, desc, keep_for_decode in specs:
        t0 = time.perf_counter()
        pair_dir = v1_dir / sid
        _clean_dir(pair_dir)
        ext = ".pck" if kind == "godot_pck" else (".bundle" if kind == "unityfs" else ".pak")
        base_f = pair_dir / f"base{ext}"
        target_f = pair_dir / f"target{ext}"

        if kind == "godot_pck":
            b_meta = gen.write_godot_pck(base_f, assets_v1, **kwargs)
            t_meta = gen.write_godot_pck(target_f, assets_v2, **kwargs)
            b_val = gen.validate_godot_pck(base_f)
            t_val = gen.validate_godot_pck(target_f)
        elif kind == "unityfs":
            b_meta = gen.write_unityfs(base_f, assets_v1, **kwargs)
            t_meta = gen.write_unityfs(target_f, assets_v2, **kwargs)
            b_val = gen.validate_unityfs(base_f)
            t_val = gen.validate_unityfs(target_f)
        else:
            b_meta = gen.write_unreal_pak(base_f, assets_v1, **kwargs)
            t_meta = gen.write_unreal_pak(target_f, assets_v2, **kwargs)
            b_val = gen.validate_unreal_pak(base_f)
            t_val = gen.validate_unreal_pak(target_f)

        gen_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        patch_work = pair_dir / "work"
        patch_work.mkdir()
        extra_args: list[str] = []
        if keep_for_decode:
            extra_args = [
                "--keep-patch", str(keep_samples_dir / f"{sid}.csp"),
                "--keep-base-csm", str(keep_samples_dir / f"{sid}.base.csm"),
            ]

        metrics = run_lab_json(
            "net11.0", "patch-pair",
            "--base", str(base_f),
            "--target", str(target_f),
            "--work-dir", str(patch_work),
            *extra_args,
        )
        if not metrics.get("verified"):
            raise RuntimeError(f"SHA-256 verification failed on {sid}!")

        log(
            f"  {sid}: target={metrics['targetBytes']/1e6:.2f}MB, csp={metrics['cspBytes']/1e6:.2f}MB, "
            f"reuse={metrics['reuseRatio']*100:.1f}%, savings={metrics['savingsVsFullRatio']*100:.1f}%, "
            f"create={metrics['createMs']:.0f}ms, apply={metrics['applyMs']:.0f}ms"
        )
        results.append({
            "id": sid,
            "vertical": "v1-game-containers",
            "description": desc,
            "containerFormat": b_meta["format"],
            "containerValidation": {"base": b_val, "target": t_val},
            "generateMs": gen_ms,
            "metrics": metrics,
        })
        shutil.rmtree(pair_dir)

    shutil.rmtree(v1_dir)
    return results


# ---------------------------------------------------------------------------
# Vertical 2: Multi-Gigabyte File (>2 GiB = 3.0 GiB, isolated child processes)
# ---------------------------------------------------------------------------

def _run_v2_isolated_pair(
    *,
    sid: str,
    tfm: str,
    base_file: Path,
    target_file: Path,
    target_sha256: str,
    work_root: Path,
    idle_baseline_bytes: int,
    keep_patch_to: Path | None = None,
) -> dict[str, object]:
    """Run isolated Create and Apply child processes, measuring true VmHWM and peak extra disk."""
    create_dir = work_root / f"v2-create-{sid}-{tfm}"
    apply_dir = work_root / f"v2-apply-{sid}-{tfm}"
    _clean_dir(create_dir)
    _clean_dir(apply_dir)

    base_csm = create_dir / "base.csm"
    target_csm = create_dir / "target.csm"
    patch_csp = create_dir / "patch.csp"

    log(f"  [{tfm}] {sid}: isolated CREATE child process...")
    c_res = run_lab_json(
        tfm, "measure-phase",
        "--phase", "create",
        "--base", str(base_file),
        "--target", str(target_file),
        "--base-csm", str(base_csm),
        "--target-csm", str(target_csm),
        "--patch", str(patch_csp),
        "--output", str(create_dir / "unused.bin"),
        "--work-dir", str(create_dir),
    )

    # Move ONLY base.csm + patch.csp into clean apply_dir (base.bin stays outside in sibling v2-inputs/)
    apply_base_csm = apply_dir / "base.csm"
    apply_patch_csp = apply_dir / "patch.csp"
    shutil.copy2(base_csm, apply_base_csm)
    shutil.copy2(patch_csp, apply_patch_csp)
    if keep_patch_to is not None:
        shutil.copy2(patch_csp, keep_patch_to)
    shutil.rmtree(create_dir)

    apply_out = apply_dir / "applied.bin"
    log(f"  [{tfm}] {sid}: isolated APPLY + SHA-256 child process...")
    a_res = run_lab_json(
        tfm, "measure-phase",
        "--phase", "apply",
        "--base", str(base_file),
        "--target", str(target_file),
        "--base-csm", str(apply_base_csm),
        "--target-csm", str(apply_dir / "unused.csm"),
        "--patch", str(apply_patch_csp),
        "--output", str(apply_out),
        "--work-dir", str(apply_dir),
        "--expected-sha256", target_sha256,
    )
    shutil.rmtree(apply_dir)

    if not a_res.get("isApplied") or not a_res.get("verified"):
        raise RuntimeError(f"Vertical 2 apply/SHA-256 failed on {sid} ({tfm}): {a_res}")

    create_over_idle = int(c_res["vmHwmBytes"]) - idle_baseline_bytes
    apply_over_idle = int(a_res["vmHwmBytes"]) - idle_baseline_bytes
    target_bytes = int(c_res["targetBytes"])
    csp_bytes = int(c_res["cspBytes"])
    savings_vs_full = 1.0 - (csp_bytes / target_bytes) if target_bytes > 0 else 0.0

    log(
        f"  [{tfm}] {sid}: target={target_bytes/(1024**3):.3f}GiB, csp={csp_bytes/(1024**2):.2f}MiB "
        f"(reuse={c_res['reuseRatio']*100:.2f}%, savings={savings_vs_full*100:.2f}%), "
        f"create={c_res['createMs']/1000:.1f}s (VmHWM={c_res['vmHwmBytes']/(1024**2):.1f}MiB, +{create_over_idle/(1024**2):.1f}MiB), "
        f"apply={a_res['applyMs']/1000:.1f}s (VmHWM={a_res['vmHwmBytes']/(1024**2):.1f}MiB, +{apply_over_idle/(1024**2):.1f}MiB), "
        f"applyExtraDisk={a_res['peakWorkDirBytes']/(1024**3):.3f}GiB"
    )
    return {
        "tfm": tfm,
        "idleBaselineVmHwmBytes": idle_baseline_bytes,
        "create": {
            **c_res,
            "vmHwmOverIdleBytes": create_over_idle,
            "peakExtraDiskBytes": c_res["peakWorkDirBytes"],
            "peakExtraDiskAccounting": "clean workDir containing base.csm + target.csm + patch.csp (excludes pre-existing base.bin & target.bin)",
        },
        "apply": {
            **a_res,
            "vmHwmOverIdleBytes": apply_over_idle,
            "peakExtraDiskBytes": a_res["peakWorkDirBytes"],
            "peakExtraDiskAccounting": "clean workDir containing base.csm + patch.csp + PendingFile staging / reconstructed output.bin (excludes pre-existing base.bin)",
        },
        "savingsVsFullRatio": savings_vs_full,
        "verified": True,
    }


def run_vertical_2(
    work_root: Path,
    v2_size_mib: int,
    idle_baselines: dict[str, dict[str, object]],
    keep_samples_dir: Path,
    *,
    v2_scenario: str = "all",
    reuse_base_path: Path | None = None,
) -> list[dict[str, object]]:
    log(f"=== Vertical 2: Multi-Gigabyte File ({v2_size_mib} MiB = {v2_size_mib * 1024 * 1024:,} B, scenario={v2_scenario}) ===")
    v2_inputs = work_root / "v2-inputs"
    v2_inputs.mkdir(parents=True, exist_ok=True)
    base_file = reuse_base_path if (reuse_base_path is not None) else (v2_inputs / "base.bin")

    expected_base_bytes = v2_size_mib * 1024 * 1024
    if base_file.exists() and base_file.stat().st_size == expected_base_bytes:
        log(f"  Reusing existing {v2_size_mib} MiB deterministic base file: {base_file}")
        base_gen = {
            "path": str(base_file),
            "bytes": expected_base_bytes,
            "sha256": gen.sha256_file(base_file),
            "elapsedMs": 0.0,
            "reused": True,
        }
    else:
        log(f"  Generating {v2_size_mib} MiB deterministic base file...")
        base_gen = run_lab_json(
            "net11.0", "generate-large",
            "--output", str(base_file),
            "--seed", str(gen.SEEDS["v2_multigb_base"]),
            "--size-mib", str(v2_size_mib),
        )
        log(f"  Base generated: {base_gen['bytes']:,} B in {base_gen['elapsedMs']:.0f}ms (sha256={base_gen['sha256'][:12]}...)")

    results: list[dict[str, object]] = []

    if v2_scenario in ("all", "1pct-shift"):
        # Scenario 2A: 1% scattered mutations (spanning >2 GiB!) + 64 KiB insertion at 1.5 GiB
        n_1pct = max(1, round(v2_size_mib * 0.01))
        step_1 = max(1, v2_size_mib // n_1pct)
        regions_1pct = [min(v2_size_mib - 1, i * step_1 + 7) for i in range(n_1pct)]
        insert_offset = (v2_size_mib // 2) * 1024 * 1024  # 1.5 GiB for 3.0 GiB
        insert_bytes = 65536
        t1_file = v2_inputs / "target_1pct_shift.bin"

        log(f"  Generating 1%-shifted target ({len(regions_1pct)} regions + {insert_bytes} B insert @ {insert_offset:,})...")
        t1_gen = run_lab_json(
            "net11.0", "generate-large",
            "--output", str(t1_file),
            "--seed", str(gen.SEEDS["v2_multigb_base"]),
            "--size-mib", str(v2_size_mib),
            "--mutate-regions", ",".join(str(r) for r in regions_1pct),
            "--mutate-seed", str(gen.SEEDS["v2_multigb_mutate"]),
            "--insert-offset", str(insert_offset),
            "--insert-bytes", str(insert_bytes),
        )

        # Run isolated measurement on BOTH net11.0 AND net10.0!
        for tfm in ("net11.0", "net10.0"):
            keep_p = (keep_samples_dir / "v2-multigb-3g-1pct-shift.csp") if tfm == "net11.0" else None
            run_res = _run_v2_isolated_pair(
                sid="v2-multigb-3g-1pct-shift",
                tfm=tfm,
                base_file=base_file,
                target_file=t1_file,
                target_sha256=t1_gen["sha256"],
                work_root=work_root,
                idle_baseline_bytes=int(idle_baselines[tfm]["medianVmHwmBytes"]),
                keep_patch_to=keep_p,
            )
            results.append({
                "id": f"v2-multigb-3g-1pct-shift-{tfm}",
                "scenario": "v2-multigb-3g-1pct-shift",
                "vertical": "v2-multigb",
                "description": f"{v2_size_mib} MiB (>2 GiB) base + {len(regions_1pct)} scattered 1 MiB edits (incl. >2 GiB offsets) + {insert_bytes} B mid-file shift ({tfm})",
                "exceedsInt32Max": int(t1_gen["bytes"]) > 2_147_483_647,
                "baseGen": base_gen,
                "targetGen": t1_gen,
                "mutatedRegionsCount": len(regions_1pct),
                "mutatedRegionsAbove2GiB": sum(1 for r in regions_1pct if r >= 2048),
                "insertOffset": insert_offset,
                "insertBytes": insert_bytes,
                "isolatedRun": run_res,
            })
        t1_file.unlink()

    if v2_scenario in ("all", "5pct"):
        # Scenario 2B: 5% scattered mutations across 0..3.0 GiB (net11.0)
        n_5pct = max(1, round(v2_size_mib * 0.05))
        step_5 = max(1, v2_size_mib // n_5pct)
        regions_5pct = sorted({min(v2_size_mib - 1, i * step_5 + 3) for i in range(n_5pct)})
        t5_file = v2_inputs / "target_5pct.bin"
        log(f"  Generating 5% target ({len(regions_5pct)} scattered 1 MiB regions)...")
        t5_gen = run_lab_json(
            "net11.0", "generate-large",
            "--output", str(t5_file),
            "--seed", str(gen.SEEDS["v2_multigb_base"]),
            "--size-mib", str(v2_size_mib),
            "--mutate-regions", ",".join(str(r) for r in regions_5pct),
            "--mutate-seed", str(gen.SEEDS["v2_multigb_mutate"] + 1),
        )
        run_5_res = _run_v2_isolated_pair(
            sid="v2-multigb-3g-5pct",
            tfm="net11.0",
            base_file=base_file,
            target_file=t5_file,
            target_sha256=t5_gen["sha256"],
            work_root=work_root,
            idle_baseline_bytes=int(idle_baselines["net11.0"]["medianVmHwmBytes"]),
        )
        results.append({
            "id": "v2-multigb-3g-5pct-net11.0",
            "scenario": "v2-multigb-3g-5pct",
            "vertical": "v2-multigb",
            "description": f"{v2_size_mib} MiB (>2 GiB) base + {len(regions_5pct)} scattered 1 MiB edits (~5.0%) (net11.0)",
            "exceedsInt32Max": int(t5_gen["bytes"]) > 2_147_483_647,
            "baseGen": base_gen,
            "targetGen": t5_gen,
            "mutatedRegionsCount": len(regions_5pct),
            "mutatedRegionsAbove2GiB": sum(1 for r in regions_5pct if r >= 2048),
            "isolatedRun": run_5_res,
        })
        t5_file.unlink()

    if reuse_base_path is None and v2_inputs.exists():
        shutil.rmtree(v2_inputs)
    return results


# ---------------------------------------------------------------------------
# Vertical 3: AI Artifacts & Local Databases (9 scenarios)
# ---------------------------------------------------------------------------

def run_vertical_3(
    work_root: Path,
    scale_mib: int,
    keep_samples_dir: Path,
    *,
    v3_sub: str = "all",
) -> list[dict[str, object]]:
    log(f"=== Vertical 3: AI Artifacts & Local Databases ({scale_mib} MiB scale, sub={v3_sub}) ===")
    v3_dir = work_root / "v3"
    _clean_dir(v3_dir)
    results: list[dict[str, object]] = []

    def _exec_pair(sid: str, desc: str, base_f: Path, target_f: Path, b_val: dict, t_val: dict, gen_ms: float, keep_decode: bool) -> None:
        pwork = v3_dir / f"work_{sid}"
        _clean_dir(pwork)
        extra: list[str] = []
        if keep_decode:
            extra = [
                "--keep-patch", str(keep_samples_dir / f"{sid}.csp"),
                "--keep-base-csm", str(keep_samples_dir / f"{sid}.base.csm"),
            ]
        m = run_lab_json("net11.0", "patch-pair", "--base", str(base_f), "--target", str(target_f), "--work-dir", str(pwork), *extra)
        if not m.get("verified"):
            raise RuntimeError(f"SHA-256 verification failed on {sid}!")
        log(
            f"  {sid}: target={m['targetBytes']/1e6:.2f}MB, csp={m['cspBytes']/1e6:.2f}MB, "
            f"reuse={m['reuseRatio']*100:.1f}%, savings={m['savingsVsFullRatio']*100:.1f}%, "
            f"create={m['createMs']:.0f}ms, apply={m['applyMs']:.0f}ms"
        )
        results.append({
            "id": sid,
            "vertical": "v3-ai-and-databases",
            "description": desc,
            "containerValidation": {"base": b_val, "target": t_val},
            "generateMs": round(gen_ms, 1),
            "metrics": m,
        })
        shutil.rmtree(pwork)

    # 3A: SQLite + FTS5
    if v3_sub in ("all", "sqlite"):
        row_count = max(1200, 29000 // (64 // scale_mib))
        db_base = v3_dir / "catalog_base.db"
        t0 = time.perf_counter()
        gen.create_sqlite_catalog(db_base, row_count=row_count, seed=gen.SEEDS["v3_sqlite_base"])
        db_base_val = gen.validate_sqlite_catalog(db_base)
        base_db_ms = (time.perf_counter() - t0) * 1000.0

        for sid, pct, vac, seed, desc, keep_d in (
            ("v3-sqlite-fts5-1pct", 1.0, False, gen.SEEDS["v3_sqlite_1pct"], "SQLite 3 + FTS5 catalog (4 KiB pages, 1% SQL updates+inserts, WAL checkpointed)", True),
            ("v3-sqlite-fts5-10pct", 10.0, False, gen.SEEDS["v3_sqlite_10pct"], "SQLite 3 + FTS5 catalog (4 KiB pages, 10% SQL updates+inserts, WAL checkpointed)", False),
            ("v3-sqlite-fts5-1pct-vacuum", 1.0, True, gen.SEEDS["v3_sqlite_1pct"], "SQLite 3 + FTS5 catalog (1% SQL tx followed by VACUUM — honest degradation boundary)", False),
        ):
            t1 = time.perf_counter()
            db_tgt = v3_dir / f"{sid}.db"
            gen.mutate_sqlite_catalog(db_base, db_tgt, churn_pct=pct, seed=seed, run_vacuum=vac)
            db_tgt_val = gen.validate_sqlite_catalog(db_tgt)
            _exec_pair(sid, desc, db_base, db_tgt, db_base_val, db_tgt_val, base_db_ms + (time.perf_counter() - t1) * 1000.0, keep_d)
            db_tgt.unlink()
        db_base.unlink()

    # 3B: GGUF v3
    if v3_sub in ("all", "gguf"):
        gguf_base = v3_dir / "model_base.gguf"
        t0 = time.perf_counter()
        gen.write_gguf_v3(gguf_base, scale_mib=scale_mib, variant="base")
        gb_val = gen.validate_gguf_v3(gguf_base)
        gb_ms = (time.perf_counter() - t0) * 1000.0

        for sid, var, desc, keep_d in (
            ("v3-gguf-v3-meta-shift", "meta-shift", "GGUF v3 (+512 B chat_template & metadata growth shifting all 64 MiB tensor offsets)", True),
            ("v3-gguf-v3-lora-2pct", "lora-2pct", "GGUF v3 (LoRA-merged 2.0% tensor weight update + metadata bump)", False),
            ("v3-gguf-v3-requant", "requant", "GGUF v3 (full re-quantization, 100% weight tensors changed — negative boundary)", False),
        ):
            t1 = time.perf_counter()
            gguf_tgt = v3_dir / f"{sid}.gguf"
            gen.write_gguf_v3(gguf_tgt, scale_mib=scale_mib, variant=var)
            gt_val = gen.validate_gguf_v3(gguf_tgt)
            _exec_pair(sid, desc, gguf_base, gguf_tgt, gb_val, gt_val, gb_ms + (time.perf_counter() - t1) * 1000.0, keep_d)
            gguf_tgt.unlink()
        gguf_base.unlink()

    # 3C: ONNX Protobuf
    if v3_sub in ("all", "onnx"):
        onnx_base = v3_dir / "model_base.onnx"
        t0 = time.perf_counter()
        gen.write_onnx_model(onnx_base, scale_mib=scale_mib, variant="base")
        ob_val = gen.validate_onnx_model(onnx_base)
        ob_ms = (time.perf_counter() - t0) * 1000.0

        for sid, var, desc, keep_d in (
            ("v3-onnx-meta-postproc", "meta-postproc", "ONNX ModelProto (metadata + 2 appended post-processing NodeProtos shifting all 64 MiB initializers)", True),
            ("v3-onnx-head-2pct", "head-2pct", "ONNX ModelProto (fine-tuned classification head initializer ~2.08% changed)", False),
            ("v3-onnx-full-retrain", "full-retrain", "ONNX ModelProto (full retraining / re-quantization, all 48 initializers changed — negative boundary)", False),
        ):
            t1 = time.perf_counter()
            onnx_tgt = v3_dir / f"{sid}.onnx"
            gen.write_onnx_model(onnx_tgt, scale_mib=scale_mib, variant=var)
            ot_val = gen.validate_onnx_model(onnx_tgt)
            _exec_pair(sid, desc, onnx_base, onnx_tgt, ob_val, ot_val, ob_ms + (time.perf_counter() - t1) * 1000.0, keep_d)
            onnx_tgt.unlink()
        onnx_base.unlink()

    shutil.rmtree(v3_dir)
    return results


# ---------------------------------------------------------------------------
# Vertical 4: Desktop App Folder Control Benchmark (3 transitions)
# ---------------------------------------------------------------------------

def run_vertical_4(work_root: Path, scale_mib: int, keep_samples_dir: Path) -> list[dict[str, object]]:
    log(f"=== Vertical 4: Desktop App Folder Control Benchmark ({scale_mib} MiB DB+PAK scale, 3 transitions) ===")
    v4_dir = work_root / "v4"
    _clean_dir(v4_dir)
    base_dir = v4_dir / "app_v1"
    t0 = time.perf_counter()
    base_info = gen.build_desktop_app_base(base_dir, scale_mib=scale_mib)
    base_gen_ms = (time.perf_counter() - t0) * 1000.0
    log(f"  Built v1 Desktop App dir: {base_info['totalFiles']} files, {base_info['totalBytes']/1e6:.2f} MB")

    transitions = [
        ("v4-desktop-code-only", "code-only", "Code-only release (~2 MiB app DLLs/config/icons; 64 MiB DB & 64 MiB PAK untouched — neutral control)", False),
        ("v4-desktop-code-small-data", "code-small-data", "Code + small data release (app DLLs + 2% SQLite/FTS5 DB + 2% resource PAK — CSP sweet spot)", True),
        ("v4-desktop-code-heavy-data", "code-heavy-data", "Code + heavy data release (app DLLs + 10% SQLite/FTS5 DB + 10% resource PAK)", False),
    ]

    results = []
    for sid, trans, desc, keep_sample in transitions:
        t1 = time.perf_counter()
        tgt_dir = v4_dir / f"app_v2_{trans}"
        rel_info = gen.build_desktop_app_release(base_dir, tgt_dir, transition=trans, scale_mib=scale_mib)
        gen_ms = base_gen_ms + (time.perf_counter() - t1) * 1000.0

        bwork = v4_dir / f"work_{sid}"
        _clean_dir(bwork)
        extra: list[str] = []
        if keep_sample:
            extra = [
                "--keep-sample-csp", str(keep_samples_dir / f"{sid}.sample.csp"),
                "--keep-sample-base", str(keep_samples_dir / f"{sid}.sample.base"),
                "--keep-sample-base-csm", str(keep_samples_dir / f"{sid}.sample.base.csm"),
            ]
        m = run_lab_json(
            "net11.0", "bench-dir",
            "--base-dir", str(base_dir),
            "--target-dir", str(tgt_dir),
            "--work-dir", str(bwork),
            "--csp-threshold-bytes", "1048576",
            *extra,
        )
        if not m.get("verified"):
            raise RuntimeError(f"Desktop folder SHA-256 verification failed on {sid}!")
        log(
            f"  {sid}: fullZstd={m['fullZstdBytes']/1e6:.2f}MB, fileDiffZstd={m['fileDiffZstdBytes']/1e6:.2f}MB, "
            f"hybridCsp={m['hybridCspBytes']/1e6:.2f}MB (vs fileDiff: {m['fileDiffZstdBytes']/max(1, m['hybridCspBytes']):.2f}x)"
        )
        results.append({
            "id": sid,
            "vertical": "v4-desktop-app-folder",
            "description": desc,
            "baseInfo": base_info,
            "releaseInfo": rel_info,
            "generateMs": round(gen_ms, 1),
            "metrics": m,
        })
        shutil.rmtree(tgt_dir)
        shutil.rmtree(bwork)

    shutil.rmtree(v4_dir)
    return results


# ---------------------------------------------------------------------------
# Independent tools/csp-fixtures/decode.py Conformance Verification
# ---------------------------------------------------------------------------

def run_independent_decode_checks(
    work_root: Path,
    keep_samples_dir: Path,
    all_results: dict[str, list[dict[str, object]]],
    *,
    mode: str = "all",  # "all" | "structure" | "mirrors"
) -> dict[str, object]:
    """Run independent decode.py checks:
    1. Structure/CRC/TCSM/FileDigest verification on real full-size patches from every vertical (incl. 3.0 GiB!).
    2. Full end-to-end `decode.py --base --base-manifest` (`verdict == "valid"` + SHA-256 match) on 4 MiB mirrors
       across all 4 verticals (respecting 0.62 MiB/s pure-Python BLAKE3 throughput).
    """
    log(f"=== Independent tools/csp-fixtures/decode.py Verification (mode={mode}) ===")
    checks: dict[str, object] = {"fullSizeStructureChecks": [], "fullApplyConformanceMirrors": []}

    if mode in ("all", "structure"):
        # 1. Structure + FileDigest + embedded-CSM checks on real full-size kept patches
        len_lookup: dict[str, int] = {}
        for v1 in all_results.get("v1", []):
            len_lookup[v1["id"]] = int(v1["metrics"]["targetBytes"])
        for v2 in all_results.get("v2", []):
            if v2.get("scenario") == "v2-multigb-3g-1pct-shift" and v2["isolatedRun"]["tfm"] == "net11.0":
                len_lookup["v2-multigb-3g-1pct-shift"] = int(v2["targetGen"]["bytes"])
        for v3 in all_results.get("v3", []):
            len_lookup[v3["id"]] = int(v3["metrics"]["targetBytes"])

        for sid, expected_len in len_lookup.items():
            p = keep_samples_dir / f"{sid}.csp"
            if p.exists():
                log(f"  decode.py structure+CRC+FileDigest check on {sid} ({p.stat().st_size/1e6:.2f} MB patch)...")
                res = run_decode_py_structure(p, expected_len)
                checks["fullSizeStructureChecks"].append({"id": sid, **res})

        # Desktop sample CSP structure check (if kept)
        desk_csp = keep_samples_dir / "v4-desktop-code-small-data.sample.csp"
        if desk_csp.exists():
            v4_small = next((x for x in all_results.get("v4", []) if x["id"] == "v4-desktop-code-small-data"), None)
            if v4_small and v4_small["metrics"].get("largeFileBreakdown"):
                sample_base = keep_samples_dir / "v4-desktop-code-small-data.sample.base"
                if sample_base.exists():
                    b_len = sample_base.stat().st_size
                    best = min(v4_small["metrics"]["largeFileBreakdown"], key=lambda e: abs(int(e["baseBytes"]) - b_len))
                    log(f"  decode.py structure+CRC+FileDigest check on v4-desktop sample ({best['relativePath']})...")
                    res = run_decode_py_structure(desk_csp, int(best["targetBytes"]))
                    checks["fullSizeStructureChecks"].append({"id": f"v4-desktop-sample:{best['relativePath']}", **res})

    if mode in ("all", "mirrors"):
        # 2. Full end-to-end `decode.py --base --base-manifest` on compact 4 MiB mirrors from ALL 4 verticals!
        mirror_dir = work_root / "decode-mirrors"
        _clean_dir(mirror_dir)

        def _full_mirror(mid: str, base_f: Path, target_f: Path) -> None:
            mwork = mirror_dir / f"work_{mid}"
            _clean_dir(mwork)
            csp_p = mirror_dir / f"{mid}.csp"
            csm_p = mirror_dir / f"{mid}.base.csm"
            m = run_lab_json(
                "net11.0", "patch-pair",
                "--base", str(base_f), "--target", str(target_f),
                "--work-dir", str(mwork),
                "--keep-patch", str(csp_p), "--keep-base-csm", str(csm_p),
            )
            assert m["verified"]
            d_res = run_decode_py_full(csp_p, csm_p, base_f, m["targetSha256"])
            log(f"  decode.py FULL APPLY OK: {mid} ({m['targetBytes']/1e6:.2f} MB in {d_res['elapsedSec']:.1f}s)")
            checks["fullApplyConformanceMirrors"].append({
                "id": mid,
                "targetBytes": m["targetBytes"],
                "cspBytes": m["cspBytes"],
                **d_res,
            })
            shutil.rmtree(mwork)

        # Mirror V1: Godot PCK v2 + UnityFS LZ4 aligned (4 MiB)
        a1 = gen.build_game_assets(scale_mib=4, variant="v1")
        a2 = gen.build_game_assets(scale_mib=4, variant="v2")
        gen.write_godot_pck(mirror_dir / "v1_pck_b.pck", a1, alignment=32, stable_append_order=False)
        gen.write_godot_pck(mirror_dir / "v1_pck_t.pck", a2, alignment=32, stable_append_order=False)
        _full_mirror("mirror-v1-godot-pck-4m", mirror_dir / "v1_pck_b.pck", mirror_dir / "v1_pck_t.pck")

        gen.write_unityfs(mirror_dir / "v1_u_b.bundle", a1, mode="lz4-aligned")
        gen.write_unityfs(mirror_dir / "v1_u_t.bundle", a2, mode="lz4-aligned")
        _full_mirror("mirror-v1-unityfs-lz4-aligned-4m", mirror_dir / "v1_u_b.bundle", mirror_dir / "v1_u_t.bundle")

        # Mirror V2: 4 MiB shifted mirror using exact same C# generate-large generator
        run_lab_json("net11.0", "generate-large", "--output", str(mirror_dir / "v2_b.bin"), "--seed", str(gen.SEEDS["v2_multigb_base"]), "--size-mib", "4")
        run_lab_json(
            "net11.0", "generate-large",
            "--output", str(mirror_dir / "v2_t.bin"),
            "--seed", str(gen.SEEDS["v2_multigb_base"]),
            "--size-mib", "4",
            "--mutate-regions", "2",
            "--mutate-seed", str(gen.SEEDS["v2_multigb_mutate"]),
            "--insert-offset", str(2 * 1024 * 1024),
            "--insert-bytes", "4096",
        )
        _full_mirror("mirror-v2-multigb-4m-shift", mirror_dir / "v2_b.bin", mirror_dir / "v2_t.bin")

        # Mirror V3: SQLite+FTS5 (4 MiB), GGUF v3 (4 MiB), ONNX (4 MiB)
        gen.create_sqlite_catalog(mirror_dir / "v3_b.db", row_count=1812, seed=gen.SEEDS["v3_sqlite_base"])
        gen.mutate_sqlite_catalog(mirror_dir / "v3_b.db", mirror_dir / "v3_t.db", churn_pct=2.0, seed=gen.SEEDS["v3_sqlite_1pct"])
        _full_mirror("mirror-v3-sqlite-fts5-4m", mirror_dir / "v3_b.db", mirror_dir / "v3_t.db")

        gen.write_gguf_v3(mirror_dir / "v3_b.gguf", scale_mib=4, variant="base")
        gen.write_gguf_v3(mirror_dir / "v3_t.gguf", scale_mib=4, variant="meta-shift")
        _full_mirror("mirror-v3-gguf-v3-4m", mirror_dir / "v3_b.gguf", mirror_dir / "v3_t.gguf")

        gen.write_onnx_model(mirror_dir / "v3_b.onnx", scale_mib=4, variant="base")
        gen.write_onnx_model(mirror_dir / "v3_t.onnx", scale_mib=4, variant="meta-postproc")
        _full_mirror("mirror-v3-onnx-4m", mirror_dir / "v3_b.onnx", mirror_dir / "v3_t.onnx")

        # Mirror V4: Desktop resource PAK (4 MiB)
        gen.write_unreal_pak(mirror_dir / "v4_b.pak", a1, per_asset_zstd=False)
        gen.write_unreal_pak(mirror_dir / "v4_t.pak", gen._mutate_pak_assets_for_desktop(4, 2), per_asset_zstd=False)
        _full_mirror("mirror-v4-desktop-pak-4m", mirror_dir / "v4_b.pak", mirror_dir / "v4_t.pak")

        shutil.rmtree(mirror_dir)

    return checks


def merge_part_files(part_paths: list[Path], output_path: Path) -> None:
    """Merge staged JSON part outputs into a single canonical R1 evidence JSON file."""
    merged_verticals: dict[str, list[dict[str, object]]] = {"v1": [], "v2": [], "v3": [], "v4": []}
    struct_checks: list[dict[str, object]] = []
    mirror_checks: list[dict[str, object]] = []
    total_elapsed = 0.0
    metadata = None
    idle_baselines = None

    for pp in part_paths:
        data = json.loads(pp.read_text(encoding="utf-8"))
        if metadata is None:
            metadata = data["metadata"]
            idle_baselines = data["idleRssBaselines"]
        for vk in ("v1", "v2", "v3", "v4"):
            merged_verticals[vk].extend(data.get("verticals", {}).get(vk, []))
        dc = data.get("independentDecodePyChecks", {})
        if isinstance(dc, dict):
            struct_checks.extend(dc.get("fullSizeStructureChecks", []))
            mirror_checks.extend(dc.get("fullApplyConformanceMirrors", []))
        total_elapsed += float(data.get("totalElapsedSec", 0.0))

    # Refresh git dirty/timestamp metadata on final merged artifact
    payload = {
        "schema": "chunkshift.r1-verticals-evidence.v1",
        "metadata": metadata,
        "idleRssBaselines": idle_baselines,
        "verticals": merged_verticals,
        "independentDecodePyChecks": {
            "fullSizeStructureChecks": struct_checks,
            "fullApplyConformanceMirrors": mirror_checks,
        },
        "totalElapsedSec": round(total_elapsed, 2),
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    log(
        f"Merged {len(part_paths)} parts -> {output_path} "
        f"(v1={len(merged_verticals['v1'])}, v2={len(merged_verticals['v2'])}, "
        f"v3={len(merged_verticals['v3'])}, v4={len(merged_verticals['v4'])}, "
        f"structChecks={len(struct_checks)}, fullMirrors={len(mirror_checks)})"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run ChunkShift R1 (PATCH-CORPUS-001) applied vertical benchmarks.")
    parser.add_argument("--verticals", default="all", help="Comma-separated list of v1,v2,v3,v4, 'all', or 'none' (default: all).")
    parser.add_argument("--v2-scenario", default="all", choices=("all", "1pct-shift", "5pct"), help="Which V2 scenario(s) to run.")
    parser.add_argument("--v3-sub", default="all", choices=("all", "sqlite", "gguf", "onnx"), help="Which V3 sub-vertical to run.")
    parser.add_argument("--reuse-v2-base", type=Path, default=None, help="Optional persistent path for the 3.0 GiB V2 base file across staged V2 runs.")
    parser.add_argument("--decode-mode", default="all", choices=("all", "structure", "mirrors", "none"), help="Which decode.py checks to run (default: all).")
    parser.add_argument("--merge-parts", type=Path, nargs="+", default=None, help="Merge multiple staged JSON outputs into --output and exit.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Output JSON evidence path.")
    parser.add_argument("--work-dir", type=Path, default=Path("/tmp/chunkshift-r1-work"), help="Temporary work directory.")
    parser.add_argument("--scale-mib", type=int, default=64, choices=(4, 8, 16, 32, 64), help="Base payload scale for V1/V3/V4 (default: 64).")
    parser.add_argument("--v2-size-mib", type=int, default=3072, help="Size in MiB for V2 multi-GB file (default: 3072 = 3.0 GiB).")
    parser.add_argument("--keep-work", action="store_true", help="Do not delete temporary work directory on exit.")
    parser.add_argument("--skip-decode-py", action="store_true", help="Alias for --decode-mode none.")
    args = parser.parse_args(argv)

    if args.merge_parts:
        merge_part_files(args.merge_parts, args.output)
        return 0

    decode_mode = "none" if args.skip_decode_py else args.decode_mode
    v_str = args.verticals.strip().lower()
    if v_str == "all":
        selected = {"v1", "v2", "v3", "v4"}
    elif v_str == "none":
        selected = set()
    else:
        selected = {s.strip().lower() for s in v_str.split(",") if s.strip()}
    unknown = selected - {"v1", "v2", "v3", "v4"}
    if unknown:
        parser.error(f"Unknown vertical(s): {sorted(unknown)}")

    t_total = time.perf_counter()
    work_root = args.work_dir
    _clean_dir(work_root)
    keep_samples_dir = work_root / "kept-samples"
    keep_samples_dir.mkdir(parents=True, exist_ok=True)

    try:
        metadata = collect_provenance(args.scale_mib, args.v2_size_mib)
        idle_baselines = measure_idle_baselines()
        all_results: dict[str, list[dict[str, object]]] = {}

        if "v1" in selected:
            all_results["v1"] = run_vertical_1(work_root, args.scale_mib, keep_samples_dir)
        if "v2" in selected:
            all_results["v2"] = run_vertical_2(
                work_root,
                args.v2_size_mib,
                idle_baselines,
                keep_samples_dir,
                v2_scenario=args.v2_scenario,
                reuse_base_path=args.reuse_v2_base,
            )
        if "v3" in selected:
            all_results["v3"] = run_vertical_3(work_root, args.scale_mib, keep_samples_dir, v3_sub=args.v3_sub)
        if "v4" in selected:
            all_results["v4"] = run_vertical_4(work_root, args.scale_mib, keep_samples_dir)

        decode_checks = (
            {"skipped": True}
            if decode_mode == "none"
            else run_independent_decode_checks(work_root, keep_samples_dir, all_results, mode=decode_mode)
        )

        payload = {
            "schema": "chunkshift.r1-verticals-evidence.v1",
            "metadata": metadata,
            "idleRssBaselines": idle_baselines,
            "verticals": all_results,
            "independentDecodePyChecks": decode_checks,
            "totalElapsedSec": round(time.perf_counter() - t_total, 2),
        }

        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        log(f"DONE in {payload['totalElapsedSec']:.1f}s -> {args.output}")
        return 0
    finally:
        if not args.keep_work and work_root.exists():
            shutil.rmtree(work_root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
