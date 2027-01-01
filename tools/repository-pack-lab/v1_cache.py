"""REPO-INDEX-003 repeated batch study over previously verified Pack v1 files."""

import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path

from v1_cache_oracle import expected
from v1_scale import PROFILES, audit as audit_scale, fingerprint, launch, metadata, require, validate_projection

NAMES = ("blake", "mixed", "ceiling")
TRACES = ("repeat", "slide", "wide")
CASES = [("direct", 0), ("lru", 0)] + [
    (policy, kib * 1024) for kib in (64, 256, 1024) for policy in ("lru", "resident")
] + [("lru", 4 << 20)]


def replay(steps, policy, budget):
    """Simulate a byte LRU from independent pack groups. Order is oldest first."""
    if policy == "direct":
        return []
    held = {}
    states = []
    hits = opens = evicted = bypassed = reads = peak = live = sources = 0
    for step in steps:
        groups = step["groups"]
        if policy == "resident":
            groups = sorted(groups, key=lambda group: group[0] not in held)
        for pack, count in groups:
            size = 168 + 64 * count
            if pack in held:
                require(held.pop(pack) == size, "mutable pack")
                hits += 1
                held[pack] = size
                continue
            opens += 1
            reads += 168 + 60 * count
            if size > budget:
                bypassed += 1
            else:
                while sum(held.values()) + size > budget:
                    del held[next(iter(held))]
                    evicted += 1
            live = max(live, sum(held.values()) + size)
            sources = max(sources, len(held) + 1)
            if size <= budget:
                held[pack] = size
                peak = max(peak, sum(held.values()))
        states.append(dict(hits=hits, opens=opens, evictions=evicted, bypasses=bypassed,
                           indexBytes=reads, resident=sum(held.values()), peak=peak, livePeak=live,
                           peakSources=sources, oldestFirst=",".join(map(str, held))))
    return states


def audit_profile(name, item):
    measured = item["measured"]
    packs, count, copies = PROFILES[name]
    require(item["source"] == measured["observed"] and measured["boundsChecked"], f"{name} source")
    validate_projection(name, measured["observed"])
    sizes = measured["sizes"]
    require(sizes["keys"] == count - copies and sizes["packs"] == packs and
            sizes["copies"] == copies and sizes["keyBytes"] == 32 * (count - copies) and
            sizes["parentBytes"] == 4 * copies and sizes["coordinateBytes"] == 24 * count and
            sizes["referenceBytes"] == 8 * count and sizes["tableBytes"] >= 76 * packs,
            f"{name} layout")
    require(set(measured["traces"]) == set(item["oracle"]) == set(TRACES), "trace set")
    for trace in TRACES:
        result = measured["traces"][trace]
        steps = item["oracle"][trace]
        require(len(steps) == 4 and result["answers"] == [s["answer"] for s in steps],
                f"{name}/{trace} projection")
        require(steps[0] == steps[-1] and (trace == "slide" or steps.count(steps[0]) == 4), "repeat")
        if trace == "slide":
            require(len({s["answer"]["resultSha256"] for s in steps}) == 3, "sliding windows")
        for step in steps:
            answer, groups = step["answer"], step["groups"]
            ids = [p for p, n in groups]
            n = sum(frames for p, frames in groups)
            width = min(packs, 64) if trace == "wide" else 8
            require(ids == sorted(set(ids)) and len(ids) == answer["packs"] == width and
                    0 <= ids[0] and ids[-1] < packs and
                    all(count // packs <= frames <= (count + packs - 1) // packs for _, frames in groups),
                    "pack group order or size")
            require(answer["queries"] == 1000 and answer["hits"] == 750 and
                    (750 < answer["locations"] <= 1500 if copies else answer["locations"] == 750) and
                    answer["indexBytes"] == 168 * width + 60 * n and
                    answer["cacheBytes"] == 168 * width + 64 * n and
                    len(bytes.fromhex(answer["resultSha256"])) == 32, "answer geometry")
        cells = result["cells"]
        require([(c["policy"], c["limit"]) for c in cells] == CASES, "missing or reordered case")
        for c in cells:
            require(c["states"] == replay(steps, c["policy"], c["limit"]),
                    f'{name}/{trace}/{c["policy"]}/{c["limit"]} cache mismatch')
            require(len(c["timesUs"]) == 4 and all(len(row) == 4 and
                    all(math.isfinite(x) and x > 0 for x in row) for row in c["timesUs"]), "timings")


def audit(data):
    require(set(data["profiles"]) == set(NAMES), "profile set")
    for name in NAMES:
        audit_profile(name, data["profiles"][name])


def run(root, scale):
    root.mkdir(parents=True, exist_ok=False)
    source = scale / "results.json"
    baseline = json.loads(source.read_text())
    audit_scale(baseline)
    data = metadata("REPO-INDEX-003", "002", [145, 144], [
        "LocationColumns.cs", "LocationProbe.cs", "V1Locations.cs", "Program.cs", "V1Scale.cs",
        "BoundedIndexCache.cs", "CacheStudy.cs", "V1-CACHE.md", "v1_cache.py", "v1_cache_oracle.py",
        "v1_locations_oracle.py", "v1_scale.py", "v1_scale_oracle.py", "v1_pack_verifier.py",
        "v1_zstd_window.py", "../csm-fixtures/blake3_reference.py"])
    data.update(scaleRun=baseline["runId"], scaleSha256=fingerprint(source), profiles={})
    for name in NAMES:
        path = scale / name
        oracle = expected(path, name)
        measured = launch("v1-cache", name, path)
        item = dict(source=baseline["oracle"][name], oracle=oracle, measured=measured)
        audit_profile(name, item)
        data["profiles"][name] = item
        print(name, "verified", flush=True)
    data["finishedUtc"] = datetime.now(timezone.utc).isoformat()
    (root / "results.json").write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--audit", action="store_true", help="check the saved run without regenerating")
    mode.add_argument("--scale", type=Path, help="directory generated by v1_scale.py")
    args = parser.parse_args()
    if args.audit:
        audit(json.loads((args.directory / "results.json").read_text()))
    else:
        run(args.directory.resolve(), args.scale.resolve())
    print("cache checks passed")
