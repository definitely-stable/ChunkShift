#!/usr/bin/env python3
"""Run the scanner heavy tier after a Release build. Compare semantic.json across hosts."""

import argparse
import json
import os
from pathlib import Path
import platform
import re
import shlex
import subprocess
import tempfile
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
TEST_FILTER = "FullyQualifiedName~ChunkShift.Tests.Fuzzing.ScannerDifferentialFuzzTests"
STATE = "ChunkShift.Chunking.ChunkBoundaryState:ScanFastCdc"
RESOLVER = "ChunkShift.Chunking.FastCdcAvx2:ResolveEarliestHit"
PROFILE = "fastcdc.gear.chunkshift.v1.64k"


def read_evidence(trx, tfm, arch, avx2, seeds, iterations):
    # VSTest itself can exit successfully when a filter matches no tests.
    tests = ET.parse(trx).findall("./{*}Results/{*}UnitTestResult")
    if not tests or any(test.attrib["outcome"] != "Passed" for test in tests):
        raise ValueError(f"{trx}: expected a nonempty all-passing scanner suite")

    names = {test.attrib["testName"].split(".")[-1] for test in tests}
    for name in ("Scan002Oracle_ProductionBoundaryState_PassesStableAndCompactProfiles",
                 "Scan002Oracle_DetectsInjectedBugsAndEmitsReplayDiagnostics"):
        if name not in names:
            raise ValueError(f"{trx}: missing boundary oracle or negative control {name}")

    expected = {(group, seed) for seed in seeds for group in ("seeded", "edits")}
    expected.update((group, 20261227) for group in ("patterns", "heavy", "first", "borrow", "terminal"))
    rows = []
    for test in tests:
        for line in test.findtext("./{*}Output/{*}StdOut", "").splitlines():
            if not line.startswith("SCANNER_FUZZ "):
                continue
            row = json.loads(line.removeprefix("SCANNER_FUZZ "))
            group = row["group"]
            key = group, row["seed"]
            if key not in expected:
                raise ValueError(f"{trx}: duplicate or unexpected scanner result {key}")
            expected.remove(key)
            if (row.pop("tfm") != ".NETCoreApp,Version=v" + tfm[3:]
                    or row.pop("arch") != arch or row.pop("avx2") is not avx2
                    or row["profile"] != PROFILE or row["blake3"] != row["sha256"]
                    or row["blake3"] <= 0
                    or row["iterations"] != (iterations if group == "seeded" else 0)
                    or row["heavyBytes"] != (64 * 1024 * 1024 if group == "heavy" else 0)
                    or (group != "terminal" and not re.fullmatch("[0-9A-F]{64}", row["sequence"]))):
                raise ValueError(f"{trx}: unexpected scanner evidence {line}")
            rows.append(row)
    if expected:
        raise ValueError(f"{trx}: missing scanner cases {sorted(expected)}")
    cases = sum(row["blake3"] + row["sha256"] for row in rows)
    print(f"{tfm} {arch} avx2={avx2} profile={PROFILE} tests={len(tests)} "
          f"public_scan_cases={cases} heavy_mib=64 iterations={iterations} seeds={seeds}")
    return sorted(rows, key=lambda row: (row["group"], row["seed"]))


def run_lane(results, tfm, arch, disable_avx2, seeds, iterations):
    mode = "avx2-off" if disable_avx2 else "default"
    avx2 = arch == "X64" and not disable_avx2
    # Fresh files prevent a previous run from satisfying a missing test or JIT probe.
    lane = Path(tempfile.mkdtemp(prefix=f"{tfm}-{mode}-", dir=results))
    disasm = lane / "scanner-jit.txt"
    env = {"CHUNKSHIFT_FUZZ_SEEDS": ",".join(map(str, seeds)),
           "CHUNKSHIFT_SCANNER_FUZZ_ITERATIONS": str(iterations),
           "CHUNKSHIFT_FUZZ_HEAVY": "1"}
    if disable_avx2:
        env["DOTNET_EnableAVX2"] = "0"
    command = ["dotnet", "test", "tests/ChunkShift.Tests", "-c", "Release", "-f", tfm,
               "--no-build", "--no-restore", "--filter", TEST_FILTER]
    print("Replay:", shlex.join([f"{k}={v}" for k, v in env.items()] + command), flush=True)
    subprocess.run(command + ["--results-directory", str(lane), "--logger", "trx;LogFileName=scanner.trx",
                              "--environment", f"DOTNET_JitDisasm={STATE} {RESOLVER}",
                              "--environment", f"DOTNET_JitStdOutFile={disasm}"],
                   cwd=ROOT, env=os.environ | env, check=True)

    rows = read_evidence(lane / "scanner.trx", tfm, arch, avx2, seeds, iterations)
    # ScanFastCdc is the positive control for JIT diagnostics. ResolveEarliestHit
    # is NoInlining and called only on a real vector hit in Scan4L or Scan8L.
    jit = disasm.read_text(encoding="utf-8")
    if (f"Assembly listing for method {STATE}(" not in jit
            or (f"Assembly listing for method {RESOLVER}(" in jit) != avx2):
        raise ValueError(f"{disasm}: unexpected JIT path, expected AVX2 hit={avx2}")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-number", type=int, required=True, help="shared across all architectures")
    parser.add_argument("--iterations", type=int, required=True, help="random inputs per seed")
    parser.add_argument("--results", type=Path, required=True)
    args = parser.parse_args()
    if not 0 < args.iterations <= 2**31 - 1 or args.run_number < 0:
        parser.error("iterations must be a positive Int32 and run-number must be nonnegative")
    arch = {"x86_64": "X64", "amd64": "X64", "aarch64": "Arm64", "arm64": "Arm64"}.get(platform.machine().lower())
    if not arch:
        parser.error("expected an x64 or arm64 host")
    # Keep retained seeds. Offsets 4 and 5 are distinct from CSM and CSP fuzz lanes.
    base = (args.run_number % (2**27)) * 16
    seeds = [20261227, 20261228, 20261230, base + 4, base + 5]
    results = args.results.resolve()
    results.mkdir(parents=True, exist_ok=True)
    expected = None
    for tfm in ("net8.0", "net10.0", "net11.0"):
        for disabled in ([False, True] if arch == "X64" else [False]):
            rows = run_lane(results, tfm, arch, disabled, seeds, args.iterations)
            if expected is not None and rows != expected:
                raise ValueError(f"{tfm} disable_avx2={disabled}: scanner outputs differ across processes")
            expected = rows
    (results / "semantic.json").write_text(json.dumps(expected, indent=2, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
