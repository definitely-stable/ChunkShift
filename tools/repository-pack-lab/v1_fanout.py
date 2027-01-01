"""Short dense BatchLocate comparison, REPO-INDEX-005 run 004."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
from pathlib import Path
from statistics import median

from v1_fanout_oracle import FILTERS, WINDOWS, expected
from v1_scale import PROFILES, audit as audit_scale, fingerprint, launch, metadata, require, validate_projection
from v1_threshold import ORDERS, screen

PLANS = ["Gap32", "LowerBound", "Fanout8"]
SIZES = [q for q, *_ in WINDOWS]


def audit(data):
    require(data["experiment"] == "REPO-INDEX-005" and data["issues"] == [145, 148]
            and not data["dirty"] and len(bytes.fromhex(data["commit"])) == 20
            and data["runId"] == f'REPO-INDEX-005/RUN-{datetime.fromisoformat(data["startedUtc"]):%Y%m%d}'
                                 f'-004-{data["commit"][:7]}-linux-x64', "run metadata")
    manifest = json.dumps(data["sourceSha256"], sort_keys=True).encode()
    require(sha256(manifest).hexdigest() == data["definitionSha256"], "source manifest")
    item = data["profiles"]["ceiling"]
    m = item["measured"]
    packs, n, _ = PROFILES["ceiling"]
    validate_projection("ceiling", m["observed"])
    require(set(data["profiles"]) == {"ceiling"} and item["source"] == m["observed"]
            and m["plans"] == PLANS and m["orders"] == ORDERS
            and m["checks"] == 318 and m["edgeChecks"] == 15, "controls")
    require(m["sizes"] == dict(keys=n, copies=0, packs=packs, keyBytes=32*n,
            referenceBytes=8*n, parentBytes=0, coordinateBytes=24*n, tableBytes=88*packs), "columns")
    table = m["directory"]
    ends = table["ends"]
    require(table["bytes"] == 1024 and len(ends) == 256 and ends == item["ends"] and ends[-1] == n
            and all(type(x) is int and x >= 0 for x in ends) and sorted(ends) == ends, "fanout directory")
    require(len(table["buildUs"]) == len(table["allocated"]) == 6 and
            all(math.isfinite(x) and x > 0 for x in table["buildUs"]) and
            all(type(x) is int and x >= 1024 for x in table["allocated"]), "directory construction")

    charge = 168 * packs + 64 * n
    state = dict(hits=0, opens=packs, evictions=0, bypasses=0, indexBytes=168 * packs + 60 * n,
                 resident=charge, peak=charge, livePeak=charge, peakSources=packs,
                 oldestFirst=",".join(map(str, range(packs))))
    require(m["budget"] == 64 << 20 and m["initial"] == state, "warm cache")
    require(set(m["cases"]) == set(item["oracle"]) == set(FILTERS), "shapes")
    digests = set()
    for shape in FILTERS:
        cases = m["cases"][shape]
        oracle = item["oracle"][shape]
        require(set(cases) == set(oracle) == set(map(str, SIZES)), "case sizes")
        for q in SIZES:
            key = f"{shape}/{q}"
            cell = cases[str(q)]
            reference = oracle[str(q)]
            answer = cell["answer"]
            require(cell["directFirst"] == (q == SIZES[0]) and q > n // 32, f"{key} mode order")
            require(answer == reference["answer"] and answer["queries"] == q
                    and answer["locations"] == answer["hits"] == q - q // 4
                    and len(bytes.fromhex(answer["resultSha256"])) == 32, f"{key} projection")
            digests.add(answer["resultSha256"])
            require(reference["skipped"] == [] and answer["packs"] == packs and
                    answer["indexBytes"] == state["indexBytes"] and answer["cacheBytes"] == charge,
                    f"{key} expected complete pack coverage")
            state["hits"] += (1 + len(ORDERS)) * len(PLANS) * packs
            for mode in ("direct", "warm"):
                elapsed, search = cell[mode], cell[mode + "Search"]
                require(len(elapsed) == len(search) == len(PLANS), f"{key} {mode} plans")
                for t, s in zip(elapsed, search):
                    require(len(t) == len(s) == len(ORDERS) and
                            all(math.isfinite(a) and 0 < b < a for a, b in zip(t, s)),
                            f"{key} {mode} split timings")
    require(len(digests) == len(FILTERS) * len(SIZES), "duplicate workloads")
    require(m["final"] == state, "cache hits and final order")


def report(data):
    m = data["profiles"]["ceiling"]["measured"]
    table = m["directory"]
    print(f'Fanout8 {table["bytes"]} B, median build {median(table["buildUs"]):.1f} µs, '
          f'{median(table["allocated"]):.0f} B allocated')
    print("Paired control/candidate speedups A,B  (+ win, - loss, ? unresolved)")
    print("shape Q   LB vs Gap32 | Fanout8 vs Gap32 | Fanout8 vs LB")
    for shape in FILTERS:
        for q in SIZES:
            cell = m["cases"][shape][str(q)]
            print(f"{shape:7} {q:5}", end=" ")
            for plan, base in ((1, 0), (2, 0), (2, 1)):
                sign, (a, b) = screen(cell, plan, base)
                print(f"{a:5.2f}/{b:5.2f} {sign}", end="   ")
            print()


def run(root, scale):
    root.mkdir(parents=True, exist_ok=False)
    source = scale / "results.json"
    baseline = json.loads(source.read_text())
    audit_scale(baseline)
    data = metadata("REPO-INDEX-005", "004", [145, 148], [
        "LocationColumns.cs", "LocationProbe.cs", "V1Locations.cs", "Program.cs", "V1Scale.cs",
        "BoundedIndexCache.cs", "BatchChecks.cs", "ThresholdStudy.cs", "FanoutStudy.cs", "V1-FANOUT.md",
        "v1_fanout.py", "v1_fanout_oracle.py", "v1_threshold.py", "v1_threshold_oracle.py",
        "v1_locations_oracle.py", "v1_scale.py", "v1_scale_oracle.py", "v1_pack_verifier.py",
        "v1_zstd_window.py", "../csm-fixtures/blake3_reference.py"])
    require(not data["dirty"], "use a clean checkout for retained timing")
    path = scale / "ceiling"
    oracle, ends = expected(path)
    print("verified independent answers and fanout", flush=True)
    measured = launch("v1-fanout", "ceiling", path)
    item = dict(source=baseline["oracle"]["ceiling"], oracle=oracle, ends=ends, measured=measured)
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
    print("fanout checks passed")
