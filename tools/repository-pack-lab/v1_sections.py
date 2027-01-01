"""Paired dense reads and authenticated E2 ranges on the admitted #145 real pack layouts."""

import argparse
from bisect import bisect_left
from datetime import datetime, timezone
from functools import cache
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
from statistics import median

import v1_first as first
import v1_first_fit as fit
import v1_section_oracle as oracle
from v1_scale import BIN, DLL, REPO, fingerprint, metadata, require
from v1_segments import cost

GUARDED = REPO / "docs/research/results/data/REPO-INDEX-002-20261231-003/results.json"
GUARDED_PIN = "60d15e9e06149dd650487c62740fd572513bf29a34509ae69364a44ce509610c"
MODES = ("exact", "guarded", "direct", "e2")
TARGETS = (1, 2, 4, 8, 16)
STAGES = {**{str(g): f"real-{g * first.MIB}" for g in TARGETS},
          "mixed": "mixed-16384", "blake": "blake-16384"}
BUDGET = 64 * first.MIB


def files():
    return fit.files() + ["V1Sections.cs", "V1-SECTIONS.md", "v1_sections.py", "v1_section_oracle.py",
                          "../../src/ChunkShift.Repository/Indexes/Experimental/SectionFile.cs"]


@cache
def controls():
    require(fingerprint(GUARDED) == GUARDED_PIN, "Guarded control changed")
    old = json.loads(GUARDED.read_bytes())
    fit.audit(old)
    return {mode: dict(commit=d["commit"], sha256=d["binariesSha256"][first.ASSEMBLY])
            for mode, d in zip(MODES[:2], (fit.reference()[0], old), strict=True)}


def planned():
    # Balanced order. Each mode occupies every position once per query count.
    for index, n in enumerate((1000, 10_000, 8)):
        for r in range(4):
            for step in (0, 1, 3, 2):
                yield 1, n, r, MODES[(index + r + step) % 4], False
    for i, g in enumerate(TARGETS):
        for j, (n, cached) in enumerate(((1, False), (1000, False), (1000, True), (8, True))):
            if (n == 1000 and not cached and g == 1) or (n == 8 and g != 1):
                continue
            for mode in MODES[2:][::1 if (i + j) % 2 == 0 else -1]:
                yield g, n, 0, mode, cached


def envelope(inv):
    n, size = inv["catalogBytes"], 64 + inv["total"]
    h = oracle.HEADER.pack(b"CSGE2D01", 1, 64, 0, n, size, bytes.fromhex(inv["catalog"]))
    return dict(pin=sha256(h).hexdigest(), catalog=inv["catalog"], sections=inv["segments"],
                directoryBytes=64 + n, bytes=size, rows=inv["keys"] + inv["extras"])


def run(root, images, exact, guarded, cpu, sequence):
    require(not root.is_relative_to(REPO), "Write outside Git")
    root.mkdir(exist_ok=False, parents=True)
    require(cpu in os.sched_getaffinity(0), "Unavailable CPU")
    os.sched_setaffinity(0, {cpu})
    data = metadata(first.EXPERIMENT, sequence, [145], files())
    require(not data["dirty"] and data["commit"].encode() in (BIN / first.ASSEMBLY).read_bytes(),
            "Use a clean Release build of this revision")
    data.update(sequence=sequence, affinity=sorted(os.sched_getaffinity(0)), referenceSha256=fit.PIN,
                guardedSha256=GUARDED_PIN, controls=controls(), stages={}, cases=[])
    workers = dict(direct=DLL, e2=DLL)
    for mode, path in (("exact", exact), ("guarded", guarded)):
        control = controls()[mode]
        require(control["commit"].encode() in path.read_bytes() and fingerprint(path) == control["sha256"],
                "Unexpected control DLL")
        dest = root / mode
        shutil.copytree(BIN, dest)
        shutil.copyfile(path, dest / first.ASSEMBLY)
        workers[mode] = dest / DLL.name
        require(fingerprint(workers[mode]) == fingerprint(DLL), "Mixed lab binaries")
    old, layouts = fit.reference()
    for tag, src in STAGES.items():
        print("stage", tag, flush=True)
        inv = old["stages"][src]["inventory"]
        stage = first.worker(DLL, "index-e2-build", images / src, inv["catalog"], root / tag)
        path = root / tag / (stage["pin"] + ".e2")
        stage["oracle"] = oracle.verify(path, inv["catalog"], full=not tag.isdigit())
        require(stage["oracle"] == envelope(inv), "Independent E2 geometry")
        data["stages"][tag] = stage
    for n in (1, 8, 1000, 10_000):
        (root / f"{n}.keys").write_bytes(first.workload("real", str(n))[0])
    for g, n, r, mode, cache_images in planned():
        tag = str(g)
        inv, _ = layouts["real", g]
        is_e2 = mode == "e2"
        directory = root / tag if is_e2 else images / STAGES[tag]
        pin = data["stages"][tag]["pin"] if is_e2 else "split"
        sample = first.worker(workers[mode], "index-dense", directory, inv["catalog"], root / f"{n}.keys",
                              pin, "spares" if cache_images else "single")
        data["cases"].append(dict(goal=g, round=r, mode=mode, spares=cache_images, **sample))
        if len(data["cases"]) % 10 == 0:
            print("workers", len(data["cases"]), flush=True)
    data["finishedUtc"] = datetime.now(timezone.utc).isoformat()
    (root / "results.json").write_text(json.dumps(data, indent=2) + "\n")
    return data


@cache
def touched(goal, n):
    _, entries = fit.reference()[1]["real", goal]
    keys = first.query_keys(first.workload("real", str(n))[0])
    sizes = {}
    for i, e in enumerate(entries):
        k = bisect_left(keys, e.first)
        if k < len(keys) and keys[k] <= e.last:
            sizes[i] = e.size
    require(first.predict_entries(entries, 2, keys) ==
            dict(opens=len(sizes), bytes=sum(sizes.values()), catalogBytes=96 + 112 * len(entries)), "I/O forecast")
    return sizes


def expected_reads(sizes, mode, spares):
    if not spares:
        resident = list(sizes.values())[-1] if mode == "exact" else max(sizes.values())
        yield len(sizes), sum(sizes.values()), 0, resident
        return
    # Every tested generation fits as a whole. Touch each slot once, then
    # reuse every image. A single slot would stay active without an LRU hit.
    total = sum(sizes.values())
    yield len(sizes), total, 0, total
    yield 0, 0, len(sizes) if len(sizes) > 1 else 0, total


def audit(data):
    old, layouts = fit.reference()
    start = datetime.fromisoformat(data["startedUtc"])
    commit, seq = data["commit"], data["sequence"]
    require(data["dirty"] is False and data["experiment"] == first.EXPERIMENT and data["issues"] == [145]
            and data["controls"] == controls() and data["referenceSha256"] == fit.PIN
            and data["guardedSha256"] == GUARDED_PIN and len(data["affinity"]) == 1 and data["affinity"][0] >= 0
            and len(commit) == 40 and len(bytes.fromhex(commit)) == 20 and len(seq) == 3 and seq.isdigit()
            and data["runId"] == f"{first.EXPERIMENT}/RUN-{start:%Y%m%d}-{seq}-{commit[:7]}-linux-x64"
            and datetime.fromisoformat(data["finishedUtc"]) > start, "Run provenance")
    source = data["sourceSha256"]
    current = data["binariesSha256"][first.ASSEMBLY]
    require(set(source) == set(files()) and all(map(first.is_hash, source.values()))
            and sha256(json.dumps(source, sort_keys=True).encode()).hexdigest() == data["definitionSha256"]
            and first.is_hash(current) and first.is_hash(data["binariesSha256"][DLL.name])
            and current not in {v["sha256"] for v in controls().values()}, "Definition or binaries")
    require(set(data["stages"]) == set(STAGES), "Stage list")
    for tag, src in STAGES.items():
        stage = data["stages"][tag]
        inv = old["stages"][src]["inventory"]
        ref = envelope(inv)
        require(stage["oracle"] == ref == {k: stage[k] for k in ref}, "E2 header or geometry")
        c = stage["coverage"]
        packs = {"blake": 16, "mixed": 128}.get(tag, 1024)
        require((c["packs"], c["locations"], c["segmentsOpened"], c["bytesOpened"]) ==
                (packs, ref["rows"], ref["sections"], inv["bytes"]), "Full admission")
        require(0 < stage["exitPeak"] <= 1 << 30 and 0 < stage["finish"]["peak"] <= 1 << 30, "Stage RSS")
        cost(stage["build"])
        cost(stage["admission"])
    for spec, w in zip(planned(), data["cases"], strict=True):
        g, n, r, mode, spares = spec
        require((w["goal"], w["count"], w["round"], w["mode"], w["spares"]) == spec, "Worker order")
        inv, entries = layouts["real", g]
        keys, hits, witness = first.workload("real", str(n))
        pin = envelope(inv)["pin"] if mode == "e2" else "split"
        binary = controls()[mode]["sha256"] if mode in controls() else current
        require((w["catalog"], w["pin"], w["repositorySha256"], w["keys"], w["directoryBytes"]) ==
                (inv["catalog"], pin, binary, sha256(keys).hexdigest(), inv["catalogBytes"] + 64 * (mode == "e2")),
                "Loaded metadata or program")
        active = max(e.size for e in entries)
        limit = min(BUDGET, inv["bytes"]) if spares else active
        require(w["budget"] == BUDGET and w["maximumResidentBytes"] == limit, "Image budget")
        cost(w["open"])
        prev = w["start"]
        require(not spares or inv["bytes"] <= BUDGET, "Cache experiment needs fitting generations")
        expected = expected_reads(touched(g, n), mode, spares)
        for s, forecast in zip(w["samples"], expected, strict=True):
            require((s["hits"], s["digest"]) == (hits, witness), "Changed key, answer or position")
            require((s["opens"], s["bytes"], s["reused"], s["resident"]) == forecast
                    and 0 < s["resident"] <= limit, "Read, cache or residency mismatch")
            cost(s["batch"])
            first.resources(dict(start=prev, finish=s["finish"], exitPeak=w["exitPeak"]))
            prev = s["finish"]


def summary(data, g, n, mode, cache_images=False):
    cell = [w for w in data["cases"] if (w["goal"], w["count"], w["mode"], w["spares"]) ==
            (g, n, mode, cache_images)]
    def total(w, k):
        return w["open"][k] + w["samples"][0]["batch"][k]
    return {k: median(total(w, k) for w in cell) for k in ("ms", "cpuMs", "allocated")}


def report(data):
    print(data["runId"], "audit passed")
    for n in (1000, 10_000, 8):
        costs = [summary(data, 1, n, mode) for mode in MODES]
        print(n, "exact, guarded, direct, E2")
        for field in costs[0]:
            print(field, [round(c[field], 3) for c in costs])
    for g in TARGETS:
        print(g, "MiB", [(n, len(touched(g, n)), sum(touched(g, n).values()),
                          *(round(summary(data, g, n, m)["ms"], 2) for m in MODES[2:])) for n in (1, 1000)])
    exact, guarded, direct, e2 = (summary(data, 1, 1000, m) for m in MODES)
    passed = all(direct[k] <= min(exact[k], guarded[k]) for k in ("ms", "cpuMs"))
    passed &= direct["allocated"] <= guarded["allocated"] / 2
    passed &= summary(data, 1, 8, "direct")["cpuMs"] <= 1.10 * summary(data, 1, 8, "guarded")["cpuMs"]
    print("Dense rule", passed, "E2 latency screen", e2["ms"] <= 0.9 * direct["ms"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    selector = parser.add_mutually_exclusive_group(required=True)
    selector.add_argument("--audit", action="store_true")
    selector.add_argument("--images", type=Path)
    parser.add_argument("--exact", type=Path)
    parser.add_argument("--guarded", type=Path)
    parser.add_argument("--cpu", type=int)
    parser.add_argument("--sequence")
    args = parser.parse_args()
    if args.audit:
        saved = json.loads((args.directory / "results.json").read_bytes())
    else:
        require(args.exact and args.guarded and args.cpu is not None and args.sequence
                and len(args.sequence) == 3 and args.sequence.isdigit(), "Missing run settings")
        saved = run(args.directory.resolve(), args.images.resolve(), args.exact.resolve(),
                    args.guarded.resolve(), args.cpu, args.sequence)
    audit(saved)
    report(saved)
