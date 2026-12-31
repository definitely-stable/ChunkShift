"""REPO-INDEX-002. Short matched first reads of immutable direct-A catalogs."""

import argparse
from datetime import datetime, timezone
from functools import cache
from hashlib import sha256
import json
import os
from pathlib import Path
import random
import shutil
from statistics import median
import struct
import subprocess
from tempfile import TemporaryFile

from v1_first_oracle import LIMITS, compare, predict, predict_entries
from v1_scale import BIN, DLL, REPO, command, fingerprint, metadata, require
from v1_segment_oracle import Entry, read_catalog
from v1_segment_reuse import REFERENCE, REFERENCE_PIN, oracle
from v1_segments import PART, cost, inventory, is_hash, sources, token

EXPERIMENT = "REPO-INDEX-002"
PARENT = "f325a5ba7783e4e6d08ec6c267399e4e59ad9a98"
ASSEMBLY = "ChunkShift.Repository.dll"
MIB = 1 << 20
GOALS = {"real": (1, 2, 4, 8, 16), "1M": (1, 2, 4, 8, 16), "10M": (1, 4), "100M": (1,)}
CASES = (("real", "1"), ("real", "8"), ("real", "32"), ("real", "1000"),
         ("1M", "8"), ("1M", "cluster"), ("10M", "32"), ("100M", "1000"), ("100M", "spread"))
CHECKS = {"blake": 16_384, "mixed": 16_384, "real": MIB}


def files():
    return sources() + ["V1FirstRead.cs", "V1-FIRST-READ.md", "V1SegmentReuse.cs", "v1_first.py",
                        "v1_first_oracle.py", "v1_segment_reuse.py", "v1_vectors.py"]


@cache
def original(profile):
    workers = json.loads(REFERENCE.read_bytes())["workers"]
    if profile in GOALS and profile != "real":
        return next(s["inventory"] for s in workers["scale"]["result"]["samples"]
                    if s["inventory"]["keys"] == int(profile[:-1]) * 10**6)
    return workers["ceiling" if profile == "real" else profile]["result"]["inventory"]


@cache
def workload(profile, name):
    count = 1000 if name in ("cluster", "spread") else int(name)
    if profile == "real":
        keys, digest = oracle("real", count=count)
        return keys, count - count // 4, digest
    if name == "spread":
        ranks = [(p * PART + min(i, 3) * (PART - 1) // 3, i == 4) for p in range(200) for i in range(5)]
    elif name == "cluster":
        ranks = [(200_000 + i, False) for i in range(count)]
    else:
        draw = random.Random(145).sample(range(original(profile)["keys"]), count)
        ranks = sorted((rank, i % 4 == 3) for i, rank in enumerate(draw))
    keys = bytearray()
    digest = sha256()
    hits = 0
    for rank, absent in ranks:
        key = token(rank, int(absent))
        keys.extend(key)
        digest.update(key)
        digest.update(bytes([not absent]))
        if not absent:
            p, frame = divmod(rank, 4000)
            hits += 1
            digest.update(struct.pack("<32s32sQIIQIIIH", token(p, 2), token(p, 3), 244168, 4000,
                                      frame, 64 + frame, 1, 1, 0x527d5351, 0))
    return bytes(keys), hits, digest.hexdigest()


def query_keys(keys):
    return [k for k, in struct.iter_unpack("32s", keys)]


@cache
def synthetic(profile, goal):
    # Reconstruct the expected directory from original ranks and the
    # closed-form size bound. Digests are checked on the actual files.
    entries = []
    for block in range(0, original(profile)["keys"], PART):
        first = block
        while first < block + PART:
            count = block + PART - first
            if goal:
                count = min(count, (goal * MIB - 96) // 62)
                while 96 + 62 * count + 76 * ((first % 4000 + count + 3999) // 4000) > goal * MIB:
                    count -= 1
            packs = (first % 4000 + count + 3999) // 4000
            entries.append(Entry(1, 2, count, 0, packs, token(first), token(first + count - 1), b""))
            first += count
    return tuple(entries)


def planned():
    for index, (profile, name) in enumerate(CASES):
        modes = ["parent", "current"] + [str(g) for g in GOALS[profile] if profile != "real" or g != 16]
        for repetition in range(3 if profile == "real" else 1):
            for mode in modes[::-1] if (index + repetition) % 2 else modes:
                yield profile, name, repetition, mode


def worker(dll, *args):
    with TemporaryFile() as output:
        with subprocess.Popen(["dotnet", dll, *args], stdout=output, cwd=REPO,
                              env={**os.environ, "DOTNET_TieredCompilation": "0"}) as proc:
            _, status, usage = os.wait4(proc.pid, 0)
            proc.returncode = os.waitstatus_to_exitcode(status)
            require(proc.returncode == 0, f"Worker failed {args}")
        output.seek(0)
        data = json.load(output)
    data["exitPeak"] = 1024 * usage.ru_maxrss
    return data


def prepare_control(parent, root):
    require(command("git", "-C", parent, "rev-parse", "HEAD") == PARENT
            and not command("git", "-C", parent, "status", "--porcelain"), "Need clean parent")
    old = parent / "src/ChunkShift.Repository/bin/Release/net10.0" / ASSEMBLY
    control = root / "control"
    shutil.copytree(BIN, control)
    shutil.copyfile(old, control / ASSEMBLY)
    require(fingerprint(DLL) == fingerprint(control / DLL.name) and
            fingerprint(old) != fingerprint(BIN / ASSEMBLY), "Control substitution")
    return control / DLL.name, fingerprint(old)


def catalog(root, pin):
    path = root / (pin + ".gic")
    parent, entries = read_catalog(path.read_bytes(), bytes.fromhex(pin), LIMITS)
    require(all(e.level == 1 for e in entries), "Expected L1")
    return path, parent, entries


def stage(profile, target, source, root):
    pin = original(profile)["catalog"]
    before, _, entries = catalog(source, pin)
    root.mkdir()
    for path in [before, *(source / (e.digest.hex() + ".gix") for e in entries)]:
        os.link(path, root / path.name)
    result = worker(DLL, "index-partition", root, pin, str(target))
    inv = result["inventory"]
    after, parent, parts = catalog(root, inv["catalog"])
    require((parent == bytes.fromhex(pin)) if result["inputs"] else (after.stem == pin), "Wrong parent")
    if profile in CHECKS:
        result["directory"] = after.read_bytes().hex()
    elif profile in GOALS:
        reference = synthetic(profile, target // MIB)
        require(len(parts) == len(reference) and all(e == Entry(1, 2, r.keys, 0, r.packs, r.first, r.last, e.digest)
                for e, r in zip(parts, reference)), "Synthetic partition boundaries")
    if target == CHECKS.get(profile):
        result["comparison"] = compare(before, after)
    return result, after


def run(root, images, parent, sequence):
    root.mkdir(exist_ok=False, parents=True)
    data = metadata(EXPERIMENT, sequence, [145], files())
    require(not data["dirty"] and not root.is_relative_to(REPO), "Start clean and write outside Git")
    require(shutil.disk_usage(root).free >= 10 << 30 and fingerprint(REFERENCE) == REFERENCE_PIN, "Inputs")
    control, digest = prepare_control(parent, root)
    data.update(sequence=sequence, referenceSha256=REFERENCE_PIN, parent=PARENT, parentSha256=digest,
                sourceDirectories={}, stages={}, cases=[])
    paths = {}
    for profile in ("blake", "mixed", *GOALS):
        source = images / ("ceiling" if profile == "real" else "scale" if profile in GOALS else profile)
        before, _, _ = catalog(source, original(profile)["catalog"])
        paths[profile, 0] = before
        if profile in CHECKS:
            data["sourceDirectories"][profile] = before.read_bytes().hex()
        targets = [g * MIB for g in GOALS[profile]] if profile in GOALS else [CHECKS[profile]]
        for target in targets:
            key = f"{profile}-{target}"
            print("staging", key, flush=True)
            data["stages"][key], paths[profile, target // MIB] = stage(profile, target, source, root / key)
    (root / "stages.json").write_text(json.dumps(data["stages"]))
    last = None
    for profile, name, repetition, mode in planned():
        if last != (profile, name):
            print("paired reads", profile, name, flush=True)
            last = (profile, name)
        query = root / f"{profile}-{name}.keys"
        keys, _, _ = workload(profile, name)
        query.write_bytes(keys)
        path = paths[profile, int(mode) if mode.isdigit() else 0]
        attempt = worker(control if mode == "parent" else DLL, "index-first", path.parent, path.stem, query)
        require(all(attempt[k] == v for k, v in predict(path, 2, query_keys(keys)).items()), "Live I/O prediction")
        data["cases"].append(dict(profile=profile, name=name, repetition=repetition, mode=mode, **attempt))
    path = paths["real", 1]
    data["compatibility"] = worker(control, "index-first", path.parent, path.stem, root / "real-1000.keys")
    path = paths["100M", 1]
    print("full 100M admission", flush=True)
    data["admission"] = worker(DLL, "index-verify", path.parent, path.stem)
    data["finishedUtc"] = datetime.now(timezone.utc).isoformat()
    (root / "results.json").write_text(json.dumps(data, indent=2) + "\n")
    return data


def peak(w):
    return max(w["exitPeak"], *(w[s][k] for s in ("start", "finish") for k in ("peak", "rss")))


def resources(w):
    require(w["exitPeak"] > 0 and peak(w) <= 1 << 30, "Worker RSS")
    for s in ("start", "finish"):
        require(min(w[s][k] for k in ("rss", "peak", "managed")) > 0, "Process counters")
    for k in ("minor", "major"):
        require(w["finish"][k] >= w["start"][k] >= 0, "Fault counters")


def audited_catalog(profile, goal, inv, raw=None):
    if profile != "real" and profile in GOALS:
        entries = synthetic(profile, goal)
        require(inv["total"] <= inv["keys"] * 72, "Local disk budget")
    else:
        parent, entries = read_catalog(bytes.fromhex(raw), bytes.fromhex(inv["catalog"]), LIMITS)
        expected = bytes.fromhex(original(profile)["catalog"]) if inv != original(profile) else None
        require(parent == expected and all(e.level == 1 for e in entries), "Archive parent or level")
    inventory(inv, sum(e.keys for e in entries), sum(e.copies for e in entries),
              sum(e.packs for e in entries), len(entries))
    return entries


def audit_stages(data):
    layouts = {}
    stages = data["stages"]
    required = set()
    for profile in ("blake", "mixed", *GOALS):
        src = original(profile)
        before = audited_catalog(profile, 0, src, data["sourceDirectories"].get(profile))
        layouts[profile, 0] = src, before
        targets = [g * MIB for g in GOALS[profile]] if profile in GOALS else [CHECKS[profile]]
        for target in targets:
            key = f"{profile}-{target}"
            required.add(key)
            stage = stages[key]
            resources(stage)
            cost(stage["cost"])
            inv = stage["inventory"]
            entries = audited_catalog(profile, target // MIB, inv, stage.get("directory"))
            if profile in GOALS:
                layouts[profile, target // MIB] = inv, entries
            retained = [e for e in before if e.size <= target or e.keys == 1]
            kept = sum(e.size for e in retained)
            require((stage["source"], stage["target"], stage["inputs"], stage["outputs"]) ==
                    (src["catalog"], target, len(before) - len(retained), len(entries) - len(retained))
                    and (stage["bytesRead"], stage["bytesWritten"]) == (src["bytes"] - kept, inv["bytes"] - kept)
                    and all(e.size <= target or e.keys == 1 for e in entries), "Staging I/O or target")
            require((src["keys"], src["extras"]) == (inv["keys"], inv["extras"])
                    and (src == inv) == (stage["inputs"] == 0), "Stage inventory")
            if target == CHECKS.get(profile):
                require(stage["comparison"] == dict(source=src["catalog"], catalog=inv["catalog"],
                        sourceSegments=src["segments"], segments=inv["segments"], keys=inv["keys"],
                        copies=inv["extras"], rows=inv["keys"] + inv["extras"], packRows=inv["packRows"],
                        bytes=inv["bytes"], catalogBytes=inv["catalogBytes"]), "Independent map comparison")
    require(set(stages) == required, "Wrong targets")
    return layouts


def check_read(w, profile, name, layout):
    inv, entries = layout
    keys, hits, witness = workload(profile, name)
    require((w["catalog"], w["keys"], w["hits"], w["count"], w["digest"]) ==
            (inv["catalog"], sha256(keys).hexdigest(), hits, len(keys) // 32, witness), "Changed answers or inputs")
    require(all(w[k] == v for k, v in predict_entries(entries, 2, query_keys(keys)).items()), "Cold read I/O")
    require(0 < w["resident"] <= w["maximumResidentBytes"] == max(e.size for e in entries)
            <= w["budget"] == 64 * MIB, "Active image budget")
    cost(w["open"])
    cost(w["batch"])
    resources(w)


def audit(data):
    require(data["dirty"] is False and data["experiment"] == EXPERIMENT and data["issues"] == [145]
            and data["referenceSha256"] == fingerprint(REFERENCE) == REFERENCE_PIN, "Provenance")
    start = datetime.fromisoformat(data["startedUtc"])
    commit, sequence = data["commit"], data["sequence"]
    require(len(commit) == 40 and len(bytes.fromhex(commit)) == 20 and len(sequence) == 3 and sequence.isdigit()
            and data["runId"] == f"{EXPERIMENT}/RUN-{start:%Y%m%d}-{sequence}-{commit[:7]}-linux-x64"
            and datetime.fromisoformat(data["finishedUtc"]) > start, "Run identity")
    definition = data["sourceSha256"]
    require(set(files()) == set(definition) and all(map(is_hash, definition.values()))
            and sha256(json.dumps(definition, sort_keys=True).encode()).hexdigest() == data["definitionSha256"]
            and data["parent"] == PARENT and is_hash(data["parentSha256"])
            and is_hash(data["binariesSha256"][ASSEMBLY]) and is_hash(data["binariesSha256"][DLL.name])
            and data["parentSha256"] != data["binariesSha256"][ASSEMBLY], "Source or binary identity")
    layouts = audit_stages(data)
    for (profile, name, repetition, mode), w in zip(planned(), data["cases"], strict=True):
        require((w["profile"], w["name"], w["repetition"], w["mode"]) ==
                (profile, name, repetition, mode), "Wrong worker or order")
        check_read(w, profile, name, layouts[profile, int(mode) if mode.isdigit() else 0])
    check_read(data["compatibility"], "real", "1000", layouts["real", 1])
    verified = data["admission"]
    large, _ = layouts["100M", 1]
    require((verified["catalog"], verified["rows"], verified["segments"], verified["head"], verified["advanced"])
            == (large["catalog"], 10**8, large["segments"], None, None)
            and 0 < verified["exitPeak"] <= 1 << 30, "100M coverage")


def summarize(data):
    summary = {}
    for profile, name in CASES:
        items = [w for w in data["cases"] if (w["profile"], w["name"]) == (profile, name)]
        times = {}
        for mode in dict.fromkeys(w["mode"] for w in items):
            selected = [w for w in items if w["mode"] == mode]
            times[mode] = median(w["open"]["ms"] + w["batch"]["ms"] for w in selected)
            summary[profile, name, mode] = (times[mode], selected[0]["bytes"],
                median(w["open"]["allocated"] + w["batch"]["allocated"] for w in selected))
        print(profile, name, "first ms", {mode: round(value, 3) for mode, value in times.items()})
    same = summary["real", "1000", "current"][0] < summary["real", "1000", "parent"][0] and (
        summary["100M", "1000", "current"][2] < summary["100M", "1000", "parent"][2])
    sparse = all(summary[p, n, "current"][i] >= 2 * summary[p, n, "1"][i]
                 for p, n in (("100M", "1000"), ("real", "8")) for i in (0, 1))
    print("Same-image rule", same, "Sparse rule", sparse)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    selector = parser.add_mutually_exclusive_group(required=True)
    selector.add_argument("--audit", action="store_true")
    selector.add_argument("--images", type=Path)
    parser.add_argument("--parent", type=Path)
    parser.add_argument("--sequence")
    args = parser.parse_args()
    if args.audit:
        saved = json.loads((args.directory / "results.json").read_bytes())
    else:
        require(args.parent and args.sequence and len(args.sequence) == 3 and args.sequence.isdigit(),
                "Provide --parent and a three-digit --sequence")
        saved = run(args.directory.resolve(), args.images.resolve(), args.parent.resolve(), args.sequence)
    audit(saved)
    summarize(saved)
    print(saved["runId"], "first-read audit passed")
