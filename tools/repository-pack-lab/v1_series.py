"""REPO-PUBLISH-002/003. Verify pinned append sequences, footprint and final compaction."""

import argparse
from datetime import datetime, timezone
from functools import cache
from hashlib import sha256
import json
from math import isclose, isfinite
import os
from pathlib import Path
import shutil
from statistics import median
import struct
import subprocess

from v1_first import ASSEMBLY, worker
from v1_publication import clone_file, files as previous_files
from v1_repository_process import _pack_bytes
from v1_scale import BIN, DLL, LAB, REPO, command, fingerprint, metadata, require
from v1_segments import cost, is_hash
from v1_series_oracle import verify_series
from v1_vectors import encode

EXPERIMENT = "REPO-PUBLISH-002"
CONTROL = "86cdfc55cab22543765cf443119fd3c9970c0f9a"
SORT_EXPERIMENT = "REPO-PUBLISH-003"
FOLD = "6a6ea356372e6040d97d5a88d81aaf4f0aa6af1b"
SMALL = ("spread", "local")
LANES = ("control", "candidate")
# Hard pins also fix the order-independent physical pack set and every retained GIX.
PINS = {
    "mixed": (128, 64_000, "3881fcd09e1eee6cd4636c6cdd408f7a6daf232d29520a33ebcba86edea86eae",
              "b00af9b4c292d83fb95dba8048d211ded4f515dddcb825199d63294072ca6509"),
    "wide": (2000, 2_000_000, "09b2a95606a4cdcf21affd531124e9ab26dd9bbf55875913dc18f23ee2b838f3",
             "760e9ac093e3323d048388cbf3eb68e0a78cc5376fbd61967ae58b7b6505ac82"),
    "spill": (2200, 2_200_000, "61ab640771aca108b1d4bb4ba7cdf512ef95b3d88954ac816768f0edca86a33e",
              "3bc487ab229d2fd3ea9f9bb98db0f2d44910939e7fd23b475f8ff221ea058c4f")
}
PROFILES = {"wide": ("wide", 3), "spill": ("spill", 3), "spread": ("mixed", 32), "local": ("mixed", 32)}
PHASES = ("packsMs", "stageMs", "rootMs", "genMs", "refMs", "reopenMs", "indexMs", "depsMs", "swapMs",
          "syncMs", "finishMs")
DETAILS = ("openMs", "readMs", "hashMs", "structureMs")


def files(sized=False):
    controls = ["V1-SORT.md"] if sized else []
    return controls + previous_files() + [
        "V1Series.cs", "V1-SERIES.md", "V1RepositoryCommands.cs", "v1_series.py", "v1_series_oracle.py"]


@cache
def additions(profile, count):
    # One more copy of a real seed key and one absent negative Int64.
    common = bytes(1024 if profile in ("spread", "local") else 8)
    prefix = sha256(common).digest()[0]
    value = 0
    result = []
    for i in range(count):
        while True:
            value -= 1
            payload = struct.pack("<q", value)
            if profile != "local" or sha256(payload).digest()[0] == prefix:
                break
        result.append(encode("append", 2, sha256(f"series/{profile}/{i}".encode()).digest(),
                             [(common, None), (payload, None)]))
    return result


def plan(sized=False):
    if sized:
        lanes = ("control", "fold", "candidate")
        for profile in SMALL:
            for i in range(len(lanes)):
                for lane in lanes[i:] + lanes[:i]:
                    yield profile, i, lane, 16
        return
    for profile in PROFILES:
        for pair in range(2):
            for lane in LANES[::-1] if pair else LANES:
                yield profile, pair, lane, 16
    for mib in (8, 32, 64):
        yield "spill", 2, "candidate", mib


def summary(run):
    samples = run["samples"]
    total = sum(s["ms"] for s in samples)
    return dict(first=samples[0]["ms"], repeat=median(s["ms"] for s in samples[1:]), total=total,
                drained=total + run.get("flush", {}).get("ms", 0), maximum=max(s["ms"] for s in samples),
                stable=sum(s["stableBytesChanged"] for s in samples), peak=max(
                    run["exitPeak"], *(max(s["peak"], s["rss"]) for s in samples)))


def decision(runs):
    cells = {(r["profile"], r["pair"], r["lane"]): summary(r) for r in runs if r["pair"] < 2}
    peak = max(summary(r)["peak"] for r in runs)
    adopt = peak <= 1 << 30
    for profile, (seed, _) in PROFILES.items():
        paired = [[cells[profile, pair, lane] for lane in LANES] for pair in range(2)]
        if seed == "mixed":
            adopt &= all(b["stable"] == 0 < a["stable"] and b["drained"] <= 1.15 * a["drained"]
                         for a, b in paired)
            adopt &= sum(b["drained"] for _, b in paired) < sum(a["drained"] for a, _ in paired)
        else:
            adopt &= all(b["first"] < a["first"] and b["repeat"] < a["repeat"] for a, b in paired)
    return dict(peakBytes=peak, screen="ADOPT" if adopt else "DEFER")


def snapshot(root):
    # Outside the timers. Include immutable objects, intermediates, final head and lock.
    payload = {p.relative_to(root).as_posix(): fingerprint(p) for p in root.rglob("*") if p.is_file()}
    return sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def sort_decision(runs):
    peak = max(summary(r)["peak"] for r in runs)
    adopt = peak <= 1 << 30
    by = {(r["profile"], r["pair"], r["lane"]): r for r in runs}
    for profile in SMALL:
        new_times, prior_times = [], []
        for i in range(3):
            old, new = (by[profile, i, lane] for lane in ("fold", "candidate"))
            require(is_hash(new["snapshot"]) and old["snapshot"] == new["snapshot"], "Changed persisted bytes")
            pairs = zip(old["samples"], new["samples"], strict=True)
            saved = sum(a["allocated"] - b["allocated"] for a, b in pairs)
            adopt &= saved >= len(new["samples"]) * (5 << 20)
            new_times.append(summary(new)["drained"])
            prior_times.append(summary(old)["drained"])
        adopt &= sum(new_times) <= 1.15 * sum(prior_times)
    return dict(peakBytes=peak, screen="ADOPT" if adopt else "DEFER")


def check_sample(s, seq, locations):
    cost(s)
    require(s["sequence"] == seq and s["locations"] == locations and
            all(is_hash(s[k]) for k in ("generation", "catalog", "root")), "Wrong generation")
    require(all(isfinite(s[k]) and s[k] >= 0 for k in PHASES + DETAILS) and
            isclose(s["ms"], sum(s[k] for k in PHASES), abs_tol=0.001) and
            sum(s[k] for k in DETAILS) <= s["indexMs"] + 0.001, "Phase accounting")
    require(0 < s["parsedBytes"] <= s["imageBytes"] <= s["rchar"] and
            s["imageBytes"] >= s["activeGixBytes"] >= s["addedGixBytes"] >= s["stableBytesChanged"] >= 0 and
            min(s["rss"], s["peak"], s["wchar"]) > 0, "Invalid process or segment counters")
    require(0 < s["l0"] <= 8 and s["stable"] >= 1 and
            s["inheritedLocations"] in (0, locations - 2), "Invalid coverage or topology")


def audit(data, verify_source=False):
    started = datetime.fromisoformat(data["startedUtc"])
    seq, commit = data["sequence"], data["commit"]
    experiment = data["experiment"]
    sized = experiment == SORT_EXPERIMENT
    require(experiment in (EXPERIMENT, SORT_EXPERIMENT) and data["issues"] == [11, 139, 145] and data["dirty"] is False
            and len(seq) == 3 and seq.isascii() and seq.isdigit() and data["cpuId"] >= 0
            and len(commit) == 40 and bytes.fromhex(commit).hex() == commit and data["control"] == CONTROL
            and data["runId"] == f"{experiment}/RUN-{started:%Y%m%d}-{seq}-{commit[:7]}-linux-x64"
            and datetime.fromisoformat(data["finishedUtc"]) > started, "Run identity")
    hashes = data["sourceSha256"]
    require(set(hashes) == set(files(sized)) and all(is_hash(h) for h in hashes.values()) and
            sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest() == data["definitionSha256"]
            and all(is_hash(data["binariesSha256"][name]) for name in (ASSEMBLY, DLL.name))
            and is_hash(data["controlSha256"]) and data["controlSha256"] != data["binariesSha256"][ASSEMBLY],
            "Source or binary fingerprints")
    if sized:
        require(data["fold"] == FOLD and is_hash(data["foldSha256"]) and
                data["foldSha256"] not in (data["controlSha256"], data["binariesSha256"][ASSEMBLY]), "Fold control")
    if verify_source:
        for name in files(sized):
            path = (LAB / name).resolve().relative_to(REPO)
            body = subprocess.check_output(["git", "show", f"{commit}:{path.as_posix()}"], cwd=REPO)
            require(sha256(body).hexdigest() == hashes[name], f"Source mismatch {name}")
    require(set(data["seeds"]) == ({"mixed"} if sized else set(PINS)), "Unexpected seed set")
    for kind, seed in data["seeds"].items():
        check_seed(seed, PINS[kind])
    for profile in SMALL if sized else PROFILES:
        _, count = PROFILES[profile]
        require(data["added"][profile] == [p["sha256OfSuppliedImage"] for p in additions(profile, count)],
                "Wrong additions")
    roots, observations, snapshots = {}, {}, {}
    for trial, run in zip(plan(sized), data["runs"], strict=True):
        profile, pair, lane, mib = trial
        kind, count = PROFILES[profile]
        seed = data["seeds"][kind]
        require((run["profile"], run["pair"], run["lane"], run["mib"]) == trial and run["verified"] is True
                and run["runtime"] == data["runs"][0]["runtime"] and run["exitPeak"] > 0, "Worker provenance")
        for seq, sample in zip(range(2, 2 + count), run["samples"], strict=True):
            check_sample(sample, seq, seed["locations"] + 2 * (seq - 1))
            require(roots.setdefault((profile, seq), sample["root"]) == sample["root"], "Divergent membership")
            # Only the original control diverges, starting with the ninth append.
            key = profile, seq, lane == "control" and seq > 9
            pins = tuple(sample[k] for k in ("catalog", "generation", "l0", "stable", "activeGixBytes",
                                             "addedGixBytes", "stableBytesChanged"))
            require(observations.setdefault(key, pins) == pins, "Non-reproducible catalog")
            reused = sample["inheritedLocations"] != 0
            require((seq != 2 or not reused) and (seq == 2 or sample["stableBytesChanged"] > 0 or reused)
                    and (sample["parsedBytes"] < sample["imageBytes"]) == (lane != "control" and reused),
                    "Unexpected structural reuse")
        require(("flush" in run) == (kind == "mixed"), "Expected a final explicit compaction for series only")
        if kind == "mixed":
            flush = run["flush"]
            require(flush["root"] == sample["root"] and flush["sequence"] == count + 2 and
                    flush["locations"] == sample["locations"] and isfinite(flush["ms"]) and
                    min(flush["ms"], flush["rchar"], flush["wchar"]) > 0, "Final compaction")
        if sized:
            key = profile, lane == "control"
            require(is_hash(run["snapshot"]) and snapshots.setdefault(key, run["snapshot"]) == run["snapshot"],
                    "Non-reproducible final directory")
    decide = sort_decision if sized else decision
    require(decide(data["runs"]) == data["decision"], "Incorrect screen")
    return data["decision"]


def check_seed(seed, expected):
    require(tuple(seed[k] for k in ("packs", "locations", "root", "catalog")) == expected and
            is_hash(seed["space"]) and is_hash(seed["generation"]), "Unexpected seed pins")
    image = struct.pack("<8sHH4xQ8x32x", b"CSREPG01", 1, 160, 1)
    image += bytes.fromhex(seed["root"] + seed["catalog"] + seed["space"])
    require(sha256(image).hexdigest() == seed["generation"], "Genesis pin")


def run(root, args):
    control, seeds = args.control.resolve(), args.seeds.resolve()
    require(command("git", "-C", control, "rev-parse", "HEAD") == CONTROL and
            not command("git", "-C", control, "status", "--porcelain"), "Use a clean instrumented control")
    require(not root.is_relative_to(REPO) and not root.is_relative_to(control), "Use an isolated output directory")
    os.sched_setaffinity(0, {args.cpu})
    root.mkdir(parents=True)
    sized = args.fold_control is not None
    data = metadata(SORT_EXPERIMENT if sized else EXPERIMENT, args.sequence, [11, 139, 145], files(sized))
    require(not data["dirty"], "Use a clean revision")
    old = control / "src/ChunkShift.Repository/bin/Release/net10.0" / ASSEMBLY
    for binary, rev in ((DLL, data["commit"]), (BIN / ASSEMBLY, data["commit"]), (old, CONTROL)):
        require(("+" + rev).encode() in binary.read_bytes(), f"Rebuild {binary}")
    other = root / "control"
    shutil.copytree(BIN, other)
    shutil.copyfile(old, other / ASSEMBLY)
    require(fingerprint(DLL) == fingerprint(other / DLL.name) and fingerprint(old) == fingerprint(other / ASSEMBLY),
            "Different driver or control")
    data.update(sequence=args.sequence, cpuId=args.cpu, control=CONTROL, controlSha256=fingerprint(old),
                seeds={}, added={}, runs=[])
    workers = {"candidate": DLL, "control": other / DLL.name}
    if sized:
        fold = args.fold_control.resolve()
        require(("+" + FOLD).encode() in fold.read_bytes(), "Rebuild the fold control")
        shutil.copytree(BIN, root / "fold")
        shutil.copyfile(fold, root / "fold" / ASSEMBLY)
        workers["fold"] = root / "fold" / DLL.name
        data.update(fold=FOLD, foldSha256=fingerprint(fold))
        require(fingerprint(workers["fold"]) == fingerprint(DLL) and
                fingerprint(root / "fold" / ASSEMBLY) == data["foldSha256"], "Incorrect fold worker")
    for kind in ("mixed",) if sized else PINS:
        pins = PINS[kind]
        seed = json.loads((seeds / f"seed-{kind}.json").read_bytes())
        check_seed(seed, pins)
        verify_series(seeds / f"basis-{kind}", seed, [], [])
        data["seeds"][kind] = seed
    for profile in SMALL if sized else PROFILES:
        _, count = PROFILES[profile]
        add = root / (profile + "-add")
        add.mkdir()
        packs = additions(profile, count)
        data["added"][profile] = [p["sha256OfSuppliedImage"] for p in packs]
        for i, pack in enumerate(packs):
            (add / f"{i}.pack").write_bytes(_pack_bytes(pack))
    for profile, pair, lane, mib in plan(sized):
        kind, count = PROFILES[profile]
        target = root / f"{profile}-{pair}-{lane}-{mib}"
        shutil.copytree(seeds / f"basis-{kind}", target, copy_function=clone_file)
        dll = workers[lane]
        params = (kind, root / (profile + "-add"), target, str(count), str(mib))
        result = worker(dll, "repo-series", "run", *params)
        trial = dict(profile=profile, pair=pair, lane=lane, mib=mib, **result)
        data["runs"].append(trial)
        (root / "workers.json").write_text(json.dumps(data) + "\n")
        samples = trial["samples"]
        metrics = verify_series(target, data["seeds"][kind], additions(profile, count), samples)
        for sample, counters in zip(samples, metrics, strict=True):
            sample.update(counters)
        if kind == "mixed":
            trial["flush"] = worker(dll, "repo-series", "flush", *params)
        if sized:
            trial["snapshot"] = snapshot(target)
        trial["verified"] = True
        print(target.name, json.dumps(summary(trial)), flush=True)
    decide = sort_decision if sized else decision
    data.update(finishedUtc=datetime.now(timezone.utc).isoformat(), decision=decide(data["runs"]))
    (root / "results.json").write_text(json.dumps(data, separators=(",", ":")) + "\n")
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--audit", action="store_true")
    parser.add_argument("--verify-source", action="store_true")
    parser.add_argument("--seeds", type=Path)
    parser.add_argument("--control", type=Path)
    parser.add_argument("--fold-control", type=Path, help="Repository DLL at 6a6ea35 to run REPO-PUBLISH-003")
    parser.add_argument("--cpu", type=int)
    parser.add_argument("--sequence", default="001")
    options = parser.parse_args()
    path = options.directory.resolve()
    if options.audit:
        result = json.loads((path if path.is_file() else path / "results.json").read_bytes())
    else:
        if options.control is None or options.seeds is None or options.cpu is None:
            parser.error("Provide --control, --seeds and --cpu for a new run")
        require(len(options.sequence) == 3 and options.sequence.isascii() and options.sequence.isdigit(), "Sequence")
        result = run(path, options)
    print(json.dumps(audit(result, options.verify_source or not options.audit), indent=2))
