"""Short paired post-search attribution for REPO-INDEX-005, runs 005 and 006."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean, median

import v1_fanout
from v1_fanout_oracle import FILTERS, WINDOWS
from v1_scale import PROFILES, audit as audit_scale, fingerprint, launch, metadata, require, validate_projection
from v1_stages_oracle import MIXED, PACKS, expected, expected_mixed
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
    mixed = "mixed" in data["profiles"]
    profile = "mixed" if mixed else "ceiling"
    sequence = "006" if mixed else "005"
    require(data["experiment"] == "REPO-INDEX-005" and data["issues"] == [145, 148]
            and not data["dirty"] and len(bytes.fromhex(data["commit"])) == 20
            and data["runId"] == f'REPO-INDEX-005/RUN-{datetime.fromisoformat(data["startedUtc"]):%Y%m%d}'
                                 f'-{sequence}-{data["commit"][:7]}-linux-x64', "run metadata")
    manifest = json.dumps(data["sourceSha256"], sort_keys=True).encode()
    require(sha256(manifest).hexdigest() == data["definitionSha256"], "source manifest")
    if mixed:
        require(prior is None and "fanoutRun" not in data and "fanoutSha256" not in data, "mixed source")
    else:
        require(len(bytes.fromhex(data["fanoutSha256"])) == 32, "fanout digest")
    item = data["profiles"][profile]
    m = item["measured"]
    packs, n, copies = PROFILES[profile]
    validate_projection(profile, m["observed"])
    require(set(data["profiles"]) == {profile} and item["source"] == m["observed"]
            and m["orders"] == ORDERS and type(m["frequency"]) is int and m["frequency"] > 0, "source or order")
    sizes = dict(keys=n - copies, copies=copies, packs=packs, keyBytes=32 * (n - copies),
                 referenceBytes=8 * n, parentBytes=4 * copies, coordinateBytes=24 * n, tableBytes=88 * packs)
    require(m["capacity"] == (n + packs - 1) // packs and m["rowBytes"] == 104 and
            m["sizes"] == sizes, "array sizes")
    if prior is not None:
        require(prior["runId"] == data["fanoutRun"]
                and prior["profiles"]["ceiling"]["source"] == item["source"], "fanout source")

    table = sorted((sha256(f"scale-v1/{profile}/{i}".encode()).digest(), i) for i in range(packs))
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
        labels = tuple(f"p{p}" for p in MIXED[size]) if mixed else LABELS
        require(set(cases) == set(oracle) == set(labels), f"{q} workloads")
        groups = {}
        for label in labels:
            case = cases[label]
            width = packs if label in FILTERS else int(label[1:])
            key = f"{size}/{label}"
            require(set(oracle[label]) == {"answer", "countsSha256", "minRows", "maxRows"} and
                    {k: case[k] for k in oracle[label]} == oracle[label], f"{key} full projection")
            answer = case["answer"]
            if label in FILTERS and prior is not None:
                require(answer == prior["profiles"]["ceiling"]["oracle"][label][q]["answer"], f"{key} prior")
            files = range(width) if mixed else ((origin + 405 * i) % packs for i in range(width))
            touched = sorted(ids[i] for i in files)
            groups[label] = touched
            frames = sum(n // packs + (table[p][1] < n % packs) for p in touched)
            extra = answer["locations"] - answer["hits"]
            require((0 < extra <= min(copies, answer["hits"]) if mixed else extra == 0), f"{key} copies")
            require(answer["queries"] == size and answer["hits"] == size * 3 // 4
                    and answer["packs"] == width and answer["indexBytes"] == 168 * width + 60 * frames
                    and answer["cacheBytes"] == 168 * width + 64 * frames, f"{key} footprint")
            require(len(bytes.fromhex(answer["resultSha256"])) == len(bytes.fromhex(case["countsSha256"])) == 32
                    and 1 <= case["minRows"] <= answer["locations"] / width <= case["maxRows"] <= m["capacity"],
                    f"{key} group population")
            for mode in MODES:
                require(len(case[mode]) == len(ORDERS), f"{key} {mode} repeats")
                for sample in case[mode]:
                    check_sample(sample, mode, key)
        for block in range(-1, len(ORDERS)):
            for label in (reversed(labels) if block > 0 and block % 2 else labels):
                touched = groups[label]
                # Both B passes have exactly the same order. Repeating it is idempotent.
                keep = set(touched)
                lru = [p for p in lru if p not in keep] + touched
                state["hits"] += 2 * len(touched)
    state["oldestFirst"] = ",".join(map(str, lru))
    require(m["final"] == state, "final cache and LRU state")


def after_search(sample):
    return sample["total"] - sample["search"]


def components(sample):
    return (sample["group"], sample["resolve"] - sample["gather"] - sample["scatter"],
            sample["gather"], sample["scatter"])


def paired(case):
    triples = zip(*(case[mode] for mode in MODES), strict=True)
    return [(b["total"] / a["total"], after_search(d) / after_search(b)) for a, b, d in triples]


def shares(samples, denominator):
    return [mean(t / denominator(s) for t, s in zip(part, samples, strict=True))
            for part in zip(*(components(s) for s in samples), strict=True)]


def report(data):
    mixed = "mixed" in data["profiles"]
    m = data["profiles"]["mixed" if mixed else "ceiling"]["measured"]
    scale = 1000 / m["frequency"]
    selected = []
    print("Medians in ms. A, B, B post, B group, diagnostic B, search, group, residual, gather, scatter.")
    print("Next are paired B/A and diagnostic/B post [min,max], then mean diagnostic post shares (%).")
    for q, cases in m["cases"].items():
        for label, case in cases.items():
            if mixed or label in FILTERS:
                selected.append(case)
            a, b, d = (case[mode] for mode in MODES)
            times = [median(s["total"] for s in a), median(s["total"] for s in b),
                     median(map(after_search, b)), median(s["group"] for s in b),
                     median(s["total"] for s in d), median(s["search"] for s in d)]
            times.extend(map(median, zip(*(components(s) for s in d), strict=True)))
            direct, split = zip(*paired(case), strict=True)
            print(q, f"{label:7}", *(f"{t * scale:7.3f}" for t in times),
                  f"{median(direct):.2f} {median(split):.3f} [{min(split):.3f},{max(split):.3f}]",
                  *(f"{100*x:.1f}" for x in shares(d, after_search)))
    print("Mixed copies" if mixed else "Original workloads only", len(selected), "cases")
    b = [s for c in selected for s in c["fused"]]
    d = [s for c in selected for s in c["staged"]]
    ratios = [r for c in selected for _, r in paired(c)]
    print(f"B median post share {median(after_search(s)/s['total'] for s in b):.2%}, "
          f"mean group/post {mean(s['group']/after_search(s) for s in b):.2%}")
    print("Diagnostic group, residual, gather, scatter")
    for name, denominator in (("of total", lambda s: s["total"]), ("of post", after_search)):
        print(name, *(f"{x:.2%}" for x in shares(d, denominator)))
    print(f"Diagnostic/B post {median(ratios):.3f} [{min(ratios):.3f}, {max(ratios):.3f}]")


def run(root, scale, reference, mixed):
    root.mkdir(parents=True, exist_ok=False)
    source = scale / "results.json"
    baseline = json.loads(source.read_text())
    audit_scale(baseline)
    prior = None
    profile = "mixed" if mixed else "ceiling"
    if not mixed:
        old = reference / "results.json"
        prior = json.loads(old.read_text())
        v1_fanout.audit(prior)
        require(prior["profiles"][profile]["source"] == baseline["oracle"][profile], "corpus mismatch")
    data = metadata("REPO-INDEX-005", "006" if mixed else "005", [145, 148], [
        "LocationColumns.cs", "LocationProbe.cs", "V1Locations.cs", "Program.cs", "V1Scale.cs",
        "BoundedIndexCache.cs", "ThresholdStudy.cs", "FanoutStudy.cs", "StageStudy.cs", "V1-STAGES.md",
        "v1_stages.py", "v1_stages_oracle.py", "v1_cache_oracle.py", "v1_fanout.py", "v1_fanout_oracle.py",
        "v1_threshold.py", "v1_threshold_oracle.py", "v1_locations_oracle.py", "v1_scale.py",
        "v1_scale_oracle.py", "v1_pack_verifier.py", "v1_zstd_window.py", "../csm-fixtures/blake3_reference.py"])
    require(not data["dirty"], "use a clean checkout for retained timing")
    path = scale / profile
    oracle = expected_mixed(path) if mixed else expected(path)
    print("verified independent locations and group counts", flush=True)
    measured = launch("v1-stages", profile, path)
    item = dict(source=baseline["oracle"][profile], oracle=oracle, measured=measured)
    data.update(scaleRun=baseline["runId"], scaleSha256=fingerprint(source), profiles={profile: item})
    if prior is not None:
        data.update(fanoutRun=prior["runId"], fanoutSha256=fingerprint(old))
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
    variant = parser.add_mutually_exclusive_group()
    variant.add_argument("--fanout", type=Path, help="run 004 directory for the original ceiling workloads")
    variant.add_argument("--mixed", action="store_true", help="time run 006 on actual Raw/zstd copies")
    args = parser.parse_args()
    if args.audit:
        if args.mixed:
            parser.error("--audit detects the profile, use --mixed only with --scale")
        data = json.loads((args.directory / "results.json").read_text())
        prior = None
        if args.fanout:
            old = args.fanout / "results.json"
            require(fingerprint(old) == data.get("fanoutSha256"), "run 004 file digest")
            prior = json.loads(old.read_text())
            v1_fanout.audit(prior)
        audit(data, prior)
    else:
        if not args.fanout and not args.mixed:
            parser.error("--scale requires --fanout or --mixed")
        data = run(args.directory.resolve(), args.scale.resolve(), args.fanout, args.mixed)
    report(data)
    print("stage checks passed")
