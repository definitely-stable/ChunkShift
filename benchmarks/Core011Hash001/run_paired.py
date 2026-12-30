#!/usr/bin/env python3
"""Run alternating paired Managed vs Native probes for CORE011-HASH-001 (#127)."""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path


def parse_json_lines(stdout: str) -> list[dict]:
    rows = []
    for line in stdout.splitlines():
        line = line.strip()
        if line.startswith("{"):
            rows.append(json.loads(line))
    return rows


def percentile(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    k = (len(sorted_vals) - 1) * p
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return sorted_vals[int(k)]
    return sorted_vals[f] * (c - k) + sorted_vals[c] * (k - f)


def summarize(vals: list[float]) -> dict[str, float]:
    s = sorted(vals)
    p25 = percentile(s, 0.25)
    p50 = percentile(s, 0.50)
    p75 = percentile(s, 0.75)
    p95 = percentile(s, 0.95)
    return {
        "n": len(s),
        "min": round(s[0], 4),
        "p25": round(p25, 4),
        "median": round(p50, 4),
        "p75": round(p75, 4),
        "iqr": round(p75 - p25, 4),
        "p95": round(p95, 4),
        "max": round(s[-1], 4),
    }


def run_exe(exe: Path, args: list[str]) -> tuple[float, list[dict]]:
    t0 = time.perf_counter()
    proc = subprocess.run(
        [str(exe), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return elapsed_ms, parse_json_lines(proc.stdout)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--managed", type=Path, required=True)
    parser.add_argument("--native", type=Path, required=True)
    parser.add_argument("--fixtures", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=10)
    parser.add_argument("--cold-rounds", type=int, default=15)
    parser.add_argument("--raw-rounds", type=int, default=5)
    parser.add_argument("--raw-seconds", type=float, default=0.5)
    parser.add_argument("--raw-warmup", type=float, default=0.2)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    out: dict = {
        "rounds": args.rounds,
        "coldRounds": args.cold_rounds,
        "rawRounds": args.raw_rounds,
    }

    # 1. Verify + cross-backend identity check
    _, vm_rows = run_exe(args.managed, ["--mode", "verify", "--fixtures", str(args.fixtures)])
    _, vn_rows = run_exe(args.native, ["--mode", "verify", "--fixtures", str(args.fixtures)])
    vm, vn = vm_rows[0], vn_rows[0]
    if vm["manifestChecks"] != vn["manifestChecks"]:
        raise RuntimeError("Managed and Native manifestChecks diverged!")
    out["verify"] = {"managed": vm, "native": vn, "manifestChecksIdentical": True}
    print(f"[verify] PASS: official={vm['officialVectors']}, scale={vm['scaleVectors']}, "
          f"splits={vm['incrementalSplitChecks']}, csm={vm['csmFixturesVerified']} "
          f"(blake3={vm['csmBlake3Fixtures']}), manifestChecksIdentical=True")

    # 2. Cold start (alternating fresh child processes)
    cold_wall: dict[str, list[float]] = {"managed": [], "native": []}
    cold_first: dict[str, list[float]] = {"managed": [], "native": []}
    cold_digest: str | None = None
    for r in range(args.cold_rounds):
        order = [("managed", args.managed), ("native", args.native)]
        if r % 2 == 1:
            order.reverse()
        for label, exe in order:
            wall_ms, rows = run_exe(exe, ["--mode", "cold"])
            row = rows[0]
            if cold_digest is None:
                cold_digest = row["digest"]
            elif cold_digest != row["digest"]:
                raise RuntimeError(f"Cold digest mismatch: {row['digest']} != {cold_digest}")
            cold_wall[label].append(wall_ms)
            cold_first[label].append(row["firstCallMs"])
    out["cold"] = {
        "processWallMs": {k: summarize(v) for k, v in cold_wall.items()},
        "firstCallMs": {k: summarize(v) for k, v in cold_first.items()},
        "digest": cold_digest,
    }
    print(f"[cold] managed wall median={out['cold']['processWallMs']['managed']['median']} ms, "
          f"native wall median={out['cold']['processWallMs']['native']['median']} ms | "
          f"firstCall managed={out['cold']['firstCallMs']['managed']['median']} ms, "
          f"native={out['cold']['firstCallMs']['native']['median']} ms")

    # 3. Raw one-shot hashing matrix (alternating processes)
    raw_wall: dict[tuple[str, int], list[float]] = defaultdict(list)
    raw_cpu: dict[tuple[str, int], list[float]] = defaultdict(list)
    raw_cores: dict[tuple[str, int], list[float]] = defaultdict(list)
    raw_alloc: dict[tuple[str, int], list[float]] = defaultdict(list)
    raw_digests: dict[int, str] = {}
    for r in range(args.raw_rounds):
        order = [("managed", args.managed), ("native", args.native)]
        if r % 2 == 1:
            order.reverse()
        for _, exe in order:
            _, rows = run_exe(
                exe,
                ["--mode", "raw", "--seconds", str(args.raw_seconds), "--warmup", str(args.raw_warmup)],
            )
            for row in rows:
                sz = row["size"]
                if sz in raw_digests and row["lane"] != "sha256-bcl":
                    if raw_digests[sz] != row["digest"]:
                        raise RuntimeError(f"Raw digest mismatch lane={row['lane']} size={sz}")
                elif row["lane"] != "sha256-bcl":
                    raw_digests[sz] = row["digest"]
                key = (row["lane"], sz)
                raw_wall[key].append(row["gbpsWall"])
                raw_cpu[key].append(row["gbpsCpu"])
                raw_cores[key].append(row["effectiveCores"])
                raw_alloc[key].append(row["allocBytesPerCall"])
    raw_summary = []
    for (lane, sz) in sorted(raw_wall.keys(), key=lambda x: (x[1], x[0])):
        raw_summary.append({
            "lane": lane,
            "size": sz,
            "gbpsWall": summarize(raw_wall[(lane, sz)]),
            "gbpsCpu": summarize(raw_cpu[(lane, sz)]),
            "effectiveCores": summarize(raw_cores[(lane, sz)]),
            "allocBytesPerCall": summarize(raw_alloc[(lane, sz)]),
        })
    out["raw"] = raw_summary
    print(f"[raw] collected {len(raw_summary)} lane x size entries across {args.raw_rounds} paired rounds")

    # 4. End-to-end alternating isolated runs (10 rounds by default)
    e2e_wall: dict[tuple[str, str], list[float]] = defaultdict(list)
    e2e_cpu: dict[tuple[str, str], list[float]] = defaultdict(list)
    e2e_mib: dict[tuple[str, str], list[float]] = defaultdict(list)
    e2e_mib_cpu: dict[tuple[str, str], list[float]] = defaultdict(list)
    e2e_cores: dict[tuple[str, str], list[float]] = defaultdict(list)
    e2e_alloc: dict[tuple[str, str], list[float]] = defaultdict(list)
    e2e_ident: dict[str, tuple] = {}
    amdahl_samples: dict[tuple[str, str], list[float]] = defaultdict(list)

    with tempfile.NamedTemporaryFile(delete=False) as tf:
        temp_file = Path(tf.name)
    try:
        # Remove empty file so first run writes 64 MiB deterministic payload once
        temp_file.unlink()
        for r in range(args.rounds):
            order = [("managed", args.managed), ("native", args.native)]
            if r % 2 == 1:
                order.reverse()
            for label, exe in order:
                _, rows = run_exe(exe, ["--mode", "e2e", "--scenario", "all", "--temp-file", str(temp_file)])
                for row in rows:
                    if row["kind"] == "amdahl":
                        for comp, val in row["nsPerByte"].items():
                            amdahl_samples[(label, comp)].append(val)
                        continue
                    scenario = row["scenario"]
                    ident = (row["chunkCount"], row["manifestId"], row["fileDigest"], row["csmSha256"])
                    # Cross-check exact equality across Managed and Native for every BLAKE3 scenario
                    if scenario in e2e_ident:
                        if e2e_ident[scenario] != ident:
                            raise RuntimeError(
                                f"E2E identity mismatch for {scenario} ({label} round {r}): {ident} != {e2e_ident[scenario]}"
                            )
                    else:
                        e2e_ident[scenario] = ident
                    key = (label, scenario)
                    e2e_wall[key].append(row["wallMs"])
                    e2e_cpu[key].append(row["cpuMs"])
                    e2e_mib[key].append(row["mibPerSec"])
                    e2e_mib_cpu[key].append(row["mibPerCpuSec"])
                    e2e_cores[key].append(row["effectiveCores"])
                    e2e_alloc[key].append(row["allocBytes"])
            print(f"[e2e] completed round {r + 1}/{args.rounds}")
    finally:
        if temp_file.exists():
            temp_file.unlink()

    e2e_summary = {}
    for (label, scenario) in sorted(e2e_wall.keys()):
        e2e_summary.setdefault(scenario, {})[label] = {
            "wallMs": summarize(e2e_wall[(label, scenario)]),
            "cpuMs": summarize(e2e_cpu[(label, scenario)]),
            "mibPerSec": summarize(e2e_mib[(label, scenario)]),
            "mibPerCpuSec": summarize(e2e_mib_cpu[(label, scenario)]),
            "effectiveCores": summarize(e2e_cores[(label, scenario)]),
            "allocBytes": summarize(e2e_alloc[(label, scenario)]),
            "chunkCount": e2e_ident[scenario][0],
            "manifestId": e2e_ident[scenario][1],
            "csmSha256": e2e_ident[scenario][3],
        }
    out["e2e"] = e2e_summary

    amdahl_summary = {}
    for (label, comp), vals in sorted(amdahl_samples.items()):
        amdahl_summary.setdefault(label, {})[comp] = summarize(vals)
    out["amdahl"] = amdahl_summary

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(f"[done] wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
