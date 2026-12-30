"""Short paired post-search attribution for REPO-INDEX-005, run 005."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from statistics import median

import v1_fanout
from v1_fanout_oracle import FILTERS, WINDOWS
from v1_scale import PROFILES, audit as audit_scale, fingerprint, launch, metadata, require, validate_projection
from v1_stages_oracle import PACKS, expected
from v1_threshold import ORDERS

MODES = ("direct", "fused", "staged")
LABELS = (*FILTERS, *(f"p{p}" for p in reversed(PACKS[:-1])))
SAMPLES = ("total", "search", "group", "resolve", "gather", "scatter")


def check_sample(sample, mode, label):
    require(set(sample) == set(SAMPLES) and all(type(t) is int and t >= 0 for t in sample.values()),
            f"{label} timer fields")
    total, search, group, resolve, gather, scatter = (sample[k] for k in SAMPLES)
    require(search > 0 and resolve > 0 and total == search + group + resolve, f"{label} elapsed")
    require((group == 0) == (mode == "direct"), f"{label} grouping")
    if mode == "staged":
        require(gather > 0 and scatter > 0 and gather + scatter <= resolve, f"{label} staged work")
    else:
        require(gather == scatter == 0, f"{label} unexpected split")


def audit(data, prior=None):
    require(data["experiment"] == "REPO-INDEX-005" and data["issues"] == [145, 148]
            and not data["dirty"] and len(bytes.fromhex(data["commit"])) == 20
            and data["runId"] == f'REPO-INDEX-005/RUN-{datetime.fromisoformat(data["startedUtc"]):%Y%m%d}'
                                 f'-005-{data["commit"][:7]}-linux-x64', "run metadata")
    manifest = json.dumps(data["sourceSha256"], sort_keys=True).encode()
    require(sha256(manifest).hexdigest() == data["definitionSha256"]
            and len(bytes.fromhex(data["fanoutSha256"])) == 32, "source manifest")
    item = data["profiles"]["ceiling"]
    m = item["measured"]
    packs, n, _ = PROFILES["ceiling"]
    validate_projection("ceiling", m["observed"])
    require(set(data["profiles"]) == {"ceiling"} and item["source"] == m["observed"]
            and m["orders"] == ORDERS and m["frequency"] > 0, "source or order")
    require(m["capacity"] == (n + packs - 1) // packs and m["rowBytes"] == 104 and
            m["sizes"] == dict(keys=n, copies=0, packs=packs, keyBytes=32*n,
            referenceBytes=8*n, parentBytes=0, coordinateBytes=24*n, tableBytes=88*packs), "array sizes")
    if prior is not None:
        require(prior["runId"] == data["fanoutRun"]
                and prior["profiles"]["ceiling"]["source"] == item["source"], "fanout source")

    table = sorted((sha256(f"scale-v1/ceiling/{i}".encode()).digest(), i) for i in range(packs))
    ids = {file: rank for rank, (_, file) in enumerate(table)}
    lru = list(range(packs))
    charge = 168 * packs + 64 * n
    state = dict(hits=0, opens=packs, evictions=0, bypasses=0, indexBytes=168 * packs + 60 * n,
                 resident=charge, peak=charge, livePeak=charge, peakSources=packs,
                 oldestFirst=",".join(map(str, lru)))
    require(m["budget"] == 64 << 20 and m["initial"] == state, "warm cache")
    require(set(item["oracle"]) == set(m["cases"]) == {str(q) for q, *_ in WINDOWS}, "query sizes")
    for size, _, _, origin in WINDOWS:
        q = str(size)
        cases, oracle = m["cases"][q], item["oracle"][q]
        require(set(cases) == set(oracle) == set(LABELS), f"{q} workloads")
        groups = {}
        for label in LABELS:
            case = cases[label]
            width = packs if label in FILTERS else int(label[1:])
            key = f"{size}/{label}"
            require(set(oracle[label]) == {"answer", "countsSha256", "minRows", "maxRows"} and
                    {k: case[k] for k in oracle[label]} == oracle[label], f"{key} full projection")
            answer = case["answer"]
            if label in FILTERS and prior is not None:
                require(answer == prior["profiles"]["ceiling"]["oracle"][label][q]["answer"], f"{key} prior")
            touched = sorted(ids[(origin + 405 * i) % packs] for i in range(width))
            groups[label] = touched
            frames = sum(n // packs + (table[p][1] < n % packs) for p in touched)
            require(answer["queries"] == size and answer["locations"] == answer["hits"] == size * 3 // 4
                    and answer["packs"] == width and answer["indexBytes"] == 168 * width + 60 * frames
                    and answer["cacheBytes"] == 168 * width + 64 * frames, f"{key} footprint")
            require(len(bytes.fromhex(answer["resultSha256"])) == len(bytes.fromhex(case["countsSha256"])) == 32
                    and 1 <= case["minRows"] <= answer["hits"] / width <= case["maxRows"] <= m["capacity"],
                    f"{key} group population")
            for mode in MODES:
                require(len(case[mode]) == len(ORDERS), f"{key} {mode} repeats")
                for sample in case[mode]:
                    check_sample(sample, mode, key)
        for block in range(-1, len(ORDERS)):
            for label in (reversed(LABELS) if block > 0 and block % 2 else LABELS):
                touched = groups[label]
                # Both B passes have exactly the same order. Repeating it is idempotent.
                keep = set(touched)
                lru = [p for p in lru if p not in keep] + touched
                state["hits"] += 2 * len(touched)
    state["oldestFirst"] = ",".join(map(str, lru))
    require(m["final"] == state, "final cache and LRU state")


def report(data):
    m = data["profiles"]["ceiling"]["measured"]
    scale = 1000 / m["frequency"]
    print("Medians in ms. A, fused B, diagnostic B, group, visits+control, gather, scatter")
    for q, cases in m["cases"].items():
        for label in LABELS:
            case = cases[label]
            totals = [median(s["total"] for s in case[mode]) for mode in MODES]
            staged = case["staged"]
            parts = [median(s["group"] for s in staged),
                     median(s["resolve"] - s["gather"] - s["scatter"] for s in staged),
                     median(s["gather"] for s in staged), median(s["scatter"] for s in staged)]
            print(q, f"{label:7}", *(f"{t * scale:7.3f}" for t in totals + parts))


def run(root, scale, reference):
    root.mkdir(parents=True, exist_ok=False)
    source = scale / "results.json"
    baseline = json.loads(source.read_text())
    audit_scale(baseline)
    old = reference / "results.json"
    prior = json.loads(old.read_text())
    v1_fanout.audit(prior)
    require(prior["profiles"]["ceiling"]["source"] == baseline["oracle"]["ceiling"], "corpus mismatch")
    data = metadata("REPO-INDEX-005", "005", [145, 148], [
        "LocationColumns.cs", "LocationProbe.cs", "V1Locations.cs", "Program.cs", "V1Scale.cs",
        "BoundedIndexCache.cs", "ThresholdStudy.cs", "FanoutStudy.cs", "StageStudy.cs", "V1-STAGES.md",
        "v1_stages.py", "v1_stages_oracle.py", "v1_fanout.py", "v1_fanout_oracle.py",
        "v1_threshold.py", "v1_threshold_oracle.py", "v1_locations_oracle.py", "v1_scale.py",
        "v1_scale_oracle.py", "v1_pack_verifier.py", "v1_zstd_window.py", "../csm-fixtures/blake3_reference.py"])
    require(not data["dirty"], "use a clean checkout for retained timing")
    path = scale / "ceiling"
    oracle = expected(path)
    print("verified independent locations and group counts", flush=True)
    measured = launch("v1-stages", "ceiling", path)
    item = dict(source=baseline["oracle"]["ceiling"], oracle=oracle, measured=measured)
    data.update(scaleRun=baseline["runId"], scaleSha256=fingerprint(source),
                fanoutRun=prior["runId"], fanoutSha256=fingerprint(old), profiles={"ceiling": item})
    audit(data, prior)
    data["finishedUtc"] = datetime.now(timezone.utc).isoformat()
    (root / "results.json").write_text(json.dumps(data, indent=2) + "\n")
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--audit", action="store_true", help="check the retained timings")
    mode.add_argument("--scale", type=Path, help="directory generated by v1_scale.py")
    parser.add_argument("--fanout", type=Path, help="run 004 directory, mandatory when timing")
    args = parser.parse_args()
    if args.audit:
        data = json.loads((args.directory / "results.json").read_text())
        prior = None
        if args.fanout:
            old = args.fanout / "results.json"
            require(fingerprint(old) == data["fanoutSha256"], "run 004 file digest")
            prior = json.loads(old.read_text())
            v1_fanout.audit(prior)
        audit(data, prior)
    else:
        if not args.fanout:
            parser.error("--scale requires --fanout")
        data = run(args.directory.resolve(), args.scale.resolve(), args.fanout.resolve())
    report(data)
    print("stage checks passed")
