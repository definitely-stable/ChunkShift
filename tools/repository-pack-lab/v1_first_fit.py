"""Paired first reads on the existing catalogs. Measure reuse of larger private storage."""

import argparse
from bisect import bisect_left
from datetime import datetime, timezone
from functools import cache
from hashlib import sha256
import json
from pathlib import Path
import shutil
from statistics import median

import v1_first as first
from v1_scale import BIN, DLL, REPO, fingerprint, metadata, require

RECORDED = REPO / "docs/research/results/data/REPO-INDEX-002-20261231-001/results.json"
PIN = "9b1621cb5433a03cda6bb67fa53cceed9c7f0b98b68cf6581bd65f7e8078c644"
CELLS = (("real", "8", 0), ("real", "8", 1), ("real", "1000", 0), ("real", "1000", 1),
         ("1M", "cluster", 0), ("100M", "1000", 1), ("100M", "spread", 1))
MODES = ("exact", "capacity")


def files():
    return first.files() + ["V1IndexCommands.cs", "v1_first_fit.py", "v1_first_map.py"]


@cache
def reference():
    require(fingerprint(RECORDED) == PIN, "Changed first-read control")
    baseline = json.loads(RECORDED.read_bytes())
    first.audit(baseline)
    return baseline, first.audit_stages(baseline)


def planned(sequence):
    for index, cell in enumerate(CELLS):
        for r in range(3):
            for mode in MODES[::-1] if (index + r + int(sequence)) % 2 else MODES:
                yield *cell, r, mode


def run(root, images, exact, sequence):
    root.mkdir(exist_ok=False, parents=True)
    data = metadata(first.EXPERIMENT, sequence, [145], files())
    require(not data["dirty"] and not root.is_relative_to(REPO), "Start clean and write outside Git")
    prior, layouts = reference()
    require(prior["commit"].encode() in exact.read_bytes() and
            data["commit"].encode() in (BIN / first.ASSEMBLY).read_bytes(), "Unexpected build revision")
    control = root / "exact"
    shutil.copytree(BIN, control)
    shutil.copyfile(exact, control / first.ASSEMBLY)
    require(fingerprint(control / DLL.name) == fingerprint(DLL), "Different lab")
    data.update(sequence=sequence, referenceSha256=PIN, exactCommit=prior["commit"],
                exactSha256=fingerprint(exact), cases=[])
    last = None
    for profile, name, goal, r, mode in planned(sequence):
        if last != (profile, name, goal):
            print(profile, name, goal, flush=True)
            last = (profile, name, goal)
        directory = images / f"{profile}-{first.MIB}"
        query = root / f"{profile}-{name}.keys"
        query.write_bytes(first.workload(profile, name)[0])
        inv, _ = layouts[profile, goal]
        dll = control / DLL.name if mode == "exact" else DLL
        sample = first.worker(dll, "index-first", directory, inv["catalog"], query)
        data["cases"].append(dict(profile=profile, name=name, goal=goal, round=r, mode=mode, **sample))
    data["finishedUtc"] = datetime.now(timezone.utc).isoformat()
    (root / "results.json").write_text(json.dumps(data, indent=2) + "\n")
    return data


@cache
def capacities(profile, name, goal):
    _, layouts = reference()
    _, entries = layouts[profile, goal]
    keys = first.query_keys(first.workload(profile, name)[0])
    sizes = []
    for entry in entries:
        i = bisect_left(keys, entry.first)
        if i < len(keys) and keys[i] <= entry.last:
            sizes.append(entry.size)
    return sizes[-1], max(sizes)


def audit(data):
    prior, layouts = reference()
    start = datetime.fromisoformat(data["startedUtc"])
    commit, sequence = data["commit"], data["sequence"]
    require(data["dirty"] is False and data["issues"] == [145] and data["experiment"] == first.EXPERIMENT
            and data["referenceSha256"] == PIN and data["exactCommit"] == prior["commit"]
            and len(sequence) == 3 and sequence.isdigit() and len(commit) == 40 and len(bytes.fromhex(commit)) == 20
            and data["runId"] == f"{first.EXPERIMENT}/RUN-{start:%Y%m%d}-{sequence}-{commit[:7]}-linux-x64"
            and datetime.fromisoformat(data["finishedUtc"]) > start, "Run provenance")
    definition = data["sourceSha256"]
    require(set(files()) == set(definition) and all(map(first.is_hash, definition.values()))
            and sha256(json.dumps(definition, sort_keys=True).encode()).hexdigest() == data["definitionSha256"]
            and first.is_hash(data["binariesSha256"][DLL.name]), "Experiment definition")
    pins = (data["exactSha256"], data["binariesSha256"][first.ASSEMBLY])
    require(all(map(first.is_hash, pins)) and pins[0] != pins[1], "Different control binaries required")
    for spec, w in zip(planned(sequence), data["cases"], strict=True):
        profile, name, goal, r, mode = spec
        require((w["profile"], w["name"], w["goal"], w["round"], w["mode"]) == spec, "Worker order")
        index = MODES.index(mode)
        require(w["repositorySha256"] == pins[index], "Loaded Repository binary")
        first.check_read(w, profile, name, layouts[profile, goal])
        require(w["resident"] == capacities(profile, name, goal)[index], "Window storage accounting")


def summarize(data):
    passed = True
    for cell in CELLS:
        samples = [w for w in data["cases"] if (w["profile"], w["name"], w["goal"]) == cell]
        def totals(field, mode):
            return median(w["open"][field] + w["batch"][field] for w in samples if w["mode"] == mode)
        ms = [totals("ms", mode) for mode in MODES]
        alloc = [totals("allocated", mode) for mode in MODES]
        print(*cell, "ms", [round(x, 2) for x in ms], "allocated B", alloc)
        if cell[0] == "100M":
            passed &= alloc[1] * 10 <= alloc[0] and ms[1] <= 1.2 * ms[0]
    print("Capacity rule", passed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    selector = parser.add_mutually_exclusive_group(required=True)
    selector.add_argument("--audit", action="store_true")
    selector.add_argument("--images", type=Path)
    parser.add_argument("--exact", type=Path)
    parser.add_argument("--sequence")
    args = parser.parse_args()
    if args.audit:
        saved = json.loads((args.directory / "results.json").read_bytes())
    else:
        require(args.exact and args.sequence and len(args.sequence) == 3 and args.sequence.isdigit(),
                "Provide --exact and a three-digit --sequence")
        saved = run(args.directory.resolve(), args.images.resolve(), args.exact.resolve(), args.sequence)
    audit(saved)
    summarize(saved)
    print(saved["runId"], "capacity replay audit passed")
