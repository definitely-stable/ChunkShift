"""Short #145 E2 adjacency experiment. Replay completed request traces, never inject sleeps."""

import argparse
from datetime import datetime, timezone
from functools import cache
from hashlib import sha256
import json
import os
from pathlib import Path
from statistics import median

import v1_first as first
import v1_range_oracle as oracle
import v1_sections as prior
from v1_scale import BIN, DLL, REPO, fingerprint, metadata, require
from v1_segments import cost

REFERENCE = REPO / "docs/research/results/data/REPO-INDEX-002-20261231-004/results.json"
REFERENCE_PIN = "f7a39c3e4252928cd63e7cbb2f690623b68a7e74cb574f045158bb10eab56717"
MODES = ("direct", "e2", "joined")
MAX_BYTES, MAX_SECTIONS = 16 << 20, 8
CACHE = {"partial": (64 << 20, ("alternating", "adjacent", "adjacent")),
         "pressure": (3 << 20, ("adjacent", "adjacent")),
         "fit": (64 << 20, ("dense", "dense"))}
# #146 RemoteCostProfile.StandardProfiles. Projection divides by 1024^2.
PROFILES = {
    "wan-object-store": dict(ttfbMs=45, mibPerSec=100, parallel=8, usdPer1000=0.0004),
    "regional-cloud-store": dict(ttfbMs=12, mibPerSec=500, parallel=16, usdPer1000=0.0004),
    "high-latency-edge": dict(ttfbMs=120, mibPerSec=25, parallel=4, usdPer1000=0.0004),
}


def files():
    return prior.files() + ["V1Ranges.cs", "V1-RANGES.md", "v1_ranges.py", "v1_range_oracle.py",
                            "../../src/ChunkShift.Repository/Indexes/Experimental/SectionRanges.cs",
                            "../repository-locality-lab/LocalityModels.cs",
                            "../repository-locality-lab/ReconstructionPlanner.cs"]


@cache
def layouts():
    require(fingerprint(REFERENCE) == REFERENCE_PIN, "Changed E2 reference")
    prior.audit(json.loads(REFERENCE.read_bytes()))
    return prior.fit.reference()[1]


def planned():
    # Three cyclic orders in the primary cells. One short observation for
    # every other shape, size and cache sequence.
    cells = [(1, n, 3) for n in ("dense", "adjacent", "scattered")]
    cells += [(g, "point", 1) for g in prior.TARGETS]
    cells += [(g, "dense", 1) for g in prior.TARGETS[1:]]
    cells += [(1, n, 1) for n in ("eight", *CACHE)]
    for i, (g, scenario, repeats) in enumerate(cells):
        for r in range(repeats):
            for j in range(len(MODES)):
                yield g, scenario, r, MODES[(i + j + r) % len(MODES)]


def project(mode, directory_bytes, requests, image_bytes, first_call):
    """Serial directory dependencies precede either serial or parallel body requests."""
    require(mode in MODES and directory_bytes > 0 and min(requests, image_bytes) >= 0
            and (requests > 0) == (image_bytes > 0), "Invalid transfer")
    meta = (1 if mode == "direct" else 2) if first_call else 0
    size = (directory_bytes if first_call else 0) + image_bytes
    gets = meta + requests
    profiles = {}
    for name, p in PROFILES.items():
        k = p["parallel"]
        waves = meta + (requests + k - 1) // k
        transfer = 1000 * size / (p["mibPerSec"] * first.MIB)
        profiles[name] = dict(waves=waves, serialMs=round(gets * p["ttfbMs"] + transfer, 6),
                              parallelMs=round(waves * p["ttfbMs"] + transfer, 6),
                              usdPerMillion=round(gets * 1000 * p["usdPer1000"], 6))
    return dict(directoryRequests=meta, requests=gets, bytes=size, profiles=profiles)


def compare_files(split, joined, inv, entries):
    # Both layouts must be the same admitted bytes, including every footer.
    # Check all E2 child pins independently, then compare split input in chunks.
    header = prior.envelope(inv)
    path = joined / (header["pin"] + ".e2")
    require(prior.oracle.verify(path, inv["catalog"], full=False) == header, "E2 changed")
    files = [(inv["catalog"] + ".gic", inv["catalogBytes"])]
    files += [(e.digest.hex() + ".gix", e.size) for e in entries]
    with path.open("rb") as source:
        source.seek(64)
        for name, size in files:
            with (split / name).open("rb") as other:
                while size:
                    n = min(size, 128 * 1024)
                    block = other.read(n)
                    require(len(block) == n and block == source.read(n), "Split and E2 differ")
                    size -= n
                require(not other.read(1), "Excess split bytes")
        require(not source.read(1), "Excess E2 bytes")
    return header


def run(root, images, sections, cpu, sequence):
    require(not root.is_relative_to(REPO) and cpu in os.sched_getaffinity(0), "Output path or CPU")
    root.mkdir(exist_ok=False, parents=True)
    os.sched_setaffinity(0, {cpu})
    data = metadata(first.EXPERIMENT, sequence, [145], files())
    require(not data["dirty"] and data["commit"].encode() in (BIN / first.ASSEMBLY).read_bytes(),
            "Use a clean Release build of this revision")
    data.update(sequence=sequence, affinity=sorted(os.sched_getaffinity(0)), referenceSha256=REFERENCE_PIN,
                profiles=PROFILES, inputs={}, cases=[])
    for g in prior.TARGETS:
        inv, entries = layouts()["real", g]
        split = images / prior.STAGES[str(g)]
        data["inputs"][str(g)] = compare_files(split, sections / str(g), inv, entries)
    for name in (*oracle.ORIGINAL, *oracle.CONTROLLED):
        (root / f"{name}.keys").write_bytes(oracle.workload(1, name)[0])
    for g, scenario, r, mode in planned():
        budget, inputs = CACHE.get(scenario, (0, (scenario,)))
        direct = mode == "direct"
        path = images / prior.STAGES[str(g)] if direct else sections / str(g)
        pin = data["inputs"][str(g)]
        sample = first.worker(DLL, "index-ranges", path, pin["catalog"], mode, "-" if direct else pin["pin"],
                              str(MAX_BYTES), str(MAX_SECTIONS), str(budget), *(root / f"{n}.keys" for n in inputs))
        for i, s in enumerate(sample["samples"]):
            s["model"] = project(mode, sample["directoryBytes"], len(s["ranges"]),
                                 sum(x["bytes"] for x in s["ranges"]), i == 0)
        data["cases"].append(dict(goal=g, scenario=scenario, round=r, **sample))
        if len(data["cases"]) % 10 == 0:
            print("workers", len(data["cases"]), flush=True)
    data["finishedUtc"] = datetime.now(timezone.utc).isoformat()
    (root / "results.json").write_text(json.dumps(data, indent=2) + "\n")
    return data


def forecast(g, scenario, step, mode):
    budget, names = CACHE.get(scenario, (0, (scenario,)))
    slots = oracle.touched(g, names[step])
    inv, entries = layouts()["real", g]
    if budget:
        if scenario == "pressure":
            # 3 MiB fits two spares behind the active slot. After the first
            # scan these are 5,6. Both are protected on the next pass.
            size = entries[0].size
            require(3 * size <= budget < 4 * size and len(slots) == 8
                    and all(entries[i].size == size for i in slots), "Pressure geometry")
            prior_slots = {5, 6} if step else set()
            resident = 3 * size
        else:
            require(inv["bytes"] <= budget, "Full generation must fit")
            prior_slots = {i for n in names[:step] for i in oracle.touched(g, n)}
            resident = sum(entries[i].size for i in prior_slots.union(slots))
    else:
        prior_slots = set()
        resident = max(entries[i].size for i in slots)
    misses = [i for i in slots if i not in prior_slots]
    if mode == "direct":
        ranges = [dict(first=i, count=1, offset=0, bytes=entries[i].size) for i in misses]
    else:
        ranges = oracle.ranges(g, misses, MAX_BYTES, MAX_SECTIONS if mode == "joined" else 1)
    return dict(ranges=ranges, opens=len(misses), bytes=sum(entries[i].size for i in misses),
                resident=resident, reused=len(slots) - len(misses))


def audit(data):
    start = datetime.fromisoformat(data["startedUtc"])
    commit, seq = data["commit"], data["sequence"]
    require(data["dirty"] is False and data["experiment"] == first.EXPERIMENT and data["issues"] == [145]
            and data["referenceSha256"] == REFERENCE_PIN and data["profiles"] == PROFILES
            and len(data["affinity"]) == 1 and data["affinity"][0] >= 0
            and len(commit) == 40 and len(bytes.fromhex(commit)) == 20 and len(seq) == 3 and seq.isdigit()
            and data["runId"] == f"{first.EXPERIMENT}/RUN-{start:%Y%m%d}-{seq}-{commit[:7]}-linux-x64"
            and datetime.fromisoformat(data["finishedUtc"]) > start, "Run provenance")
    source = data["sourceSha256"]
    binary = data["binariesSha256"][first.ASSEMBLY]
    require(set(source) == set(files()) and all(map(first.is_hash, source.values()))
            and sha256(json.dumps(source, sort_keys=True).encode()).hexdigest() == data["definitionSha256"]
            and first.is_hash(binary) and first.is_hash(data["binariesSha256"][DLL.name]), "Definition or binaries")
    require(data["inputs"] == {str(g): prior.envelope(layouts()["real", g][0]) for g in prior.TARGETS},
            "Unexpected layouts or E2 pins")
    for spec, w in zip(planned(), data["cases"], strict=True):
        g, scenario, r, mode = spec
        require((w["goal"], w["scenario"], w["round"], w["mode"]) == spec, "Worker order")
        budget, inputs = CACHE.get(scenario, (0, (scenario,)))
        inv, entries = layouts()["real", g]
        maximum = min(budget, inv["bytes"]) if budget else max(e.size for e in entries)
        pin = "-" if mode == "direct" else data["inputs"][str(g)]["pin"]
        directory = inv["catalogBytes"] + (64 if mode != "direct" else 0)
        require((w["catalog"], w["pin"], w["repositorySha256"], w["directoryBytes"]) ==
                (inv["catalog"], pin, binary, directory), "Worker pin or directory")
        require((w["budget"], w["maximum"], w["cache"], w["maxBytes"], w["maxSections"]) ==
                (budget or prior.BUDGET, maximum, bool(budget), MAX_BYTES, MAX_SECTIONS), "Reader policy")
        cost(w["open"])
        for i, (n, s) in enumerate(zip(inputs, w["samples"], strict=True)):
            keys, hits, witness = oracle.workload(g, n)
            require((s["keys"], s["count"], s["hits"], s["digest"]) ==
                    (sha256(keys).hexdigest(), len(keys) // 32, hits, witness), "Changed answer or input")
            forecasted = forecast(g, scenario, i, mode)
            require({k: s[k] for k in forecasted} == forecasted and s["resident"] <= maximum, "Range trace")
            require(s["model"] == project(mode, directory, len(forecasted["ranges"]), forecasted["bytes"], i == 0),
                    "Projection changed")
            cost(s["batch"])
            first.resources(dict(start=s["start"], finish=s["finish"], exitPeak=w["exitPeak"]))


def summary(data, g, scenario, mode, step=0):
    cell = [w for w in data["cases"] if (w["goal"], w["scenario"], w["mode"]) == (g, scenario, mode)]
    fields = ("ms", "cpuMs", "allocated")
    stats = {k: median((w["open"][k] if step == 0 else 0) + w["samples"][step]["batch"][k]
                       for w in cell) for k in fields}
    samples = [w["samples"][step] for w in cell]
    for k in ("minor", "major"):
        stats[k] = median(s["finish"][k] - s["start"][k] for s in samples)
    return dict(**stats, **samples[0]["model"], ranges=len(samples[0]["ranges"]))


def report(data):
    print(data["runId"], "trace and model audit passed")
    shapes = dict.fromkeys((g, name) for g, name, _, _ in planned())
    for g, name in shapes:
        for i in range(len(CACHE[name][1]) if name in CACHE else 1):
            values = [summary(data, g, name, m, i) for m in MODES]
            print(g, name, i, "GETs", [v["requests"] for v in values],
                  "WAN ms", [round(v["profiles"]["wan-object-store"]["parallelMs"], 2) for v in values],
                  "local ms", [round(v["ms"], 2) for v in values])
    a, _, b = (summary(data, 1, "dense", m) for m in MODES)
    passed = b["requests"] * 2 <= a["requests"] and b["bytes"] == a["bytes"] + 64
    passed &= b["profiles"]["wan-object-store"]["parallelMs"] <= 0.9 * a["profiles"]["wan-object-store"]["parallelMs"]
    print("Dense WAN follow-up screen", passed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    selector = parser.add_mutually_exclusive_group(required=True)
    selector.add_argument("--audit", action="store_true")
    selector.add_argument("--images", type=Path)
    parser.add_argument("--sections", type=Path)
    parser.add_argument("--cpu", type=int)
    parser.add_argument("--sequence")
    args = parser.parse_args()
    if args.audit:
        saved = json.loads((args.directory / "results.json").read_bytes())
    else:
        require(args.sections and args.cpu is not None and args.sequence
                and len(args.sequence) == 3 and args.sequence.isdigit(), "Missing run settings")
        saved = run(args.directory.resolve(), args.images.resolve(), args.sections.resolve(), args.cpu, args.sequence)
    audit(saved)
    report(saved)
