"""Short paired crossover study for REPO-INDEX-005, run 002."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
from pathlib import Path
from statistics import median

from v1_scale import PROFILES, audit as audit_scale, fingerprint, launch, metadata, require, validate_projection
from v1_threshold_oracle import SIZES, expected

SHAPES = ("spread", "tail", "bands")
ORDERS = [[0, 1, 2], [2, 1, 0], [1, 2, 0], [0, 2, 1], [2, 0, 1], [1, 0, 2]]
PLANS = ("merge", "gallop", "gallop8")


def audit(data):
    item = data["profiles"]["ceiling"]
    measured = item["measured"]
    packs, n, _ = PROFILES["ceiling"]
    validate_projection("ceiling", measured["observed"])
    require(set(data["profiles"]) == {"ceiling"} and item["source"] == measured["observed"]
            and measured["checks"] == 4 * 105 and measured["orders"] == ORDERS, "profile or controls")
    require(measured["sizes"] == dict(keys=n, copies=0, packs=packs, keyBytes=32*n,
            referenceBytes=8*n, parentBytes=0, coordinateBytes=24*n, tableBytes=88*packs), "columns")
    table = sorted((sha256(f"scale-v1/ceiling/{i}".encode()).digest(), n // packs + (i < n % packs))
                   for i in range(packs))
    order = list(range(packs))
    charge = 168 * packs + 64 * n
    state = dict(hits=0, opens=packs, evictions=0, bypasses=0, indexBytes=168 * packs + 60 * n,
                 resident=charge, peak=charge, livePeak=charge, peakSources=packs,
                 oldestFirst=",".join(map(str, order)))
    require(measured["budget"] == 64 << 20 and measured["initial"] == state, "warm cache")
    require(set(measured["cases"]) == set(item["oracle"]) == set(SHAPES), "shapes")
    for shape in SHAPES:
        cases = measured["cases"][shape]
        oracle = item["oracle"][shape]
        require(set(cases) == set(oracle) == set(map(str, SIZES)), "case sizes")
        for q in SIZES:
            key = f"{shape}/{q}"
            cell = cases[str(q)]
            expected_case = oracle[str(q)]
            answer = cell["answer"]
            require(cell["sparse32"] == (q <= n // 32), f"{key} historical dispatch")
            require(answer == expected_case["answer"] and answer["queries"] == q
                    and answer["locations"] == answer["hits"] == q - q // 4
                    and len(bytes.fromhex(answer["resultSha256"])) == 32, f"{key} projection")
            skipped = set(expected_case["skipped"])
            require(sorted(skipped) == expected_case["skipped"] and skipped <= set(range(packs)), "pack IDs")
            touched = [p for p in range(packs) if p not in skipped]
            frames = sum(table[p][1] for p in touched)
            require(len(touched) == answer["packs"] and answer["indexBytes"] == len(touched)*168 + 60*frames
                    and answer["cacheBytes"] == len(touched)*168 + 64*frames, f"{key} touched packs")
            order = [p for p in order if p in skipped] + touched
            state["hits"] += (1 + len(ORDERS)) * len(PLANS) * len(touched)
            for mode in ("direct", "warm"):
                times = cell[mode]
                require(len(times) == len(PLANS) and all(len(row) == len(ORDERS) and
                        all(math.isfinite(x) and x > 0 for x in row) for row in times), f"{key} {mode} samples")
    state["oldestFirst"] = ",".join(map(str, order))
    require(measured["final"] == state, "final cache state")


def compare(cases, candidate, control):
    """Report a direction only if it holds in both modes."""
    ratios = [[a / b for a, b in zip(cases[m][control], cases[m][candidate], strict=True)]
              for m in ("direct", "warm")]
    win = all(median(row) >= 1.10 and sum(x > 1 for x in row) >= 5 for row in ratios)
    return win, [median(row) for row in ratios]


def report(data):
    print("shape Q  forced gallop/merge speedup A,B  gallop8/1:32-proxy speedup A,B  (*) screen passed")
    for shape in SHAPES:
        for q in SIZES:
            cell = data["profiles"]["ceiling"]["measured"]["cases"][shape][str(q)]
            print(shape, q, end=" ")
            for plan, base in ((1, 0), (2, int(cell["sparse32"]))):
                win, (a, b) = compare(cell, plan, base)
                print(f"{a:5.2f}/{b:5.2f}{'*' if win else ' '}", end=" ")
            print()


def run(root, scale):
    root.mkdir(parents=True, exist_ok=False)
    source = scale / "results.json"
    baseline = json.loads(source.read_text())
    audit_scale(baseline)
    data = metadata("REPO-INDEX-005", "002", [145, 148], [
        "LocationColumns.cs", "LocationProbe.cs", "V1Locations.cs", "Program.cs", "V1Scale.cs",
        "BoundedIndexCache.cs", "BatchChecks.cs", "ThresholdStudy.cs", "V1-THRESHOLD.md",
        "v1_threshold.py", "v1_threshold_oracle.py", "v1_locations_oracle.py", "v1_scale.py",
        "v1_scale_oracle.py", "v1_pack_verifier.py", "v1_zstd_window.py", "../csm-fixtures/blake3_reference.py"])
    path = scale / "ceiling"
    oracle = expected(path)
    print("ceiling verified", flush=True)
    measured = launch("v1-threshold", "ceiling", path)
    item = dict(source=baseline["oracle"]["ceiling"], oracle=oracle, measured=measured)
    data.update(scaleRun=baseline["runId"], scaleSha256=fingerprint(source), profiles={"ceiling": item})
    audit(data)
    data["finishedUtc"] = datetime.now(timezone.utc).isoformat()
    (root / "results.json").write_text(json.dumps(data, indent=2) + "\n")
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--audit", action="store_true", help="check the retained results only")
    mode.add_argument("--scale", type=Path, help="directory generated by v1_scale.py")
    args = parser.parse_args()
    if args.audit:
        data = json.loads((args.directory / "results.json").read_text())
        audit(data)
    else:
        data = run(args.directory.resolve(), args.scale.resolve())
    report(data)
    print("threshold checks passed")
