"""REPO-PUBLISH-001. Matched small publications from identical pinned A snapshots."""

import argparse
from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
import json
from math import isclose
import os
from pathlib import Path
import shutil
from statistics import median
import struct
import subprocess

from test_v1_segment_oracle import catalog, seal, segment
from v1_first import ASSEMBLY, original, worker
from v1_repository_process import ROW, _exact, _pack_bytes, _row
from v1_scale import BIN, DLL, LAB, PROFILES, REPO, command, fingerprint, metadata, require
from v1_segment_oracle import read_catalog
from v1_segment_reuse import REFERENCE, REFERENCE_PIN
from v1_segments import INPUT, cost, is_hash, pack_fingerprint, sources
from v1_vectors import encode

EXPERIMENT = "REPO-PUBLISH-001"
BASE = "f51663110c539fc4e4515b34e1690d9952862bdc"
PROFILES_USED = {"mixed": 8, "ceiling": 4, "combined": 12}
LANES = ("parent", "candidate")
PHASES = ("packsMs", "stageMs", "admitToSwapMs", "finishMs")


def files():
    src = "../../src/ChunkShift.Repository/"
    return sources() + ["V1Publication.cs", "V1-PUBLICATION.md", "v1_publication.py", "v1_vectors.py",
                        "v1_repository_process.py", "test_v1_segment_oracle.py", "v1_first.py",
                        "v1_segment_reuse.py", src + "LocalObjectFile.cs", src + "NativeDirectoryBarrier.cs",
                        *sorted(src + "Catalogs/" + f.name for f in
                                (REPO / "src/ChunkShift.Repository/Catalogs").glob("*.cs"))]


def additions(profile):
    # Reuse the zero-valued first payload. Negative Int64 values are absent from both numbered fixtures.
    common = bytes(1024 if profile == "mixed" else 8)
    return [encode("extra", 2, sha256(f"append/{profile}/{i}".encode()).digest(),
                   [(common, None), (struct.pack("<q", -1 - i), None)]) for i in range(3)]


def component(profile, seed):
    """Check the independently decoded #145 profile against its original input and stable GIC pins."""
    count, frames, _ = PROFILES[profile]
    require(len(seed["packs"]) == count, "Seed shape")
    require(all(is_hash(d) and 168 <= n <= 256 << 20 for d, n in seed["packs"]) and
            sha256(b"".join(bytes.fromhex(d) for d, _ in seed["packs"])).hexdigest() == INPUT[profile],
            "Source pack fingerprint")
    rows = []
    for i, (digest, size) in enumerate(seed["packs"]):
        identity = sha256(f"scale-v1/{profile}/{i}".encode()).digest()
        rows.append((2, 0, identity, bytes.fromhex(digest), size, frames // count + int(i < frames % count)))

    parent, entries = read_catalog(bytes.fromhex(seed["gic"]), bytes.fromhex(original(profile)["catalog"]))
    require(parent is None and len(entries) == PROFILES_USED[profile] and all(e.level == 1 for e in entries),
            "Expected the original stable segments")
    return rows, entries


def witness(profile, seed, directory=None, steps=3, *, seeds=None, initialize=False):
    """Reconstruct all metadata, optionally constructing the two-level fixture from exact source pins."""
    space = seed["space"]
    require(is_hash(space), "Invalid namespace")
    prefix = f"idx-{space}/"
    if initialize:
        require(profile == "combined" and steps == 0, "Initialization is only for the combined seed")
        (directory / prefix).mkdir(parents=True)
    parts = ("ceiling", "mixed") if profile == "combined" else (profile,)
    rows, entries = [], []
    for level, name in enumerate(parts, 1):
        source = seeds[name] if profile == "combined" else seed
        packs, slots = component(name, source)
        rows.extend(packs)
        entries.extend(replace(slot, level=level) for slot in slots)
        if initialize:
            folder = directory.parent / name
            for row in packs:
                file = row[2].hex() + ".pack"
                os.link(folder / file, directory / file)
            for slot in slots:
                file = slot.digest.hex() + ".gix"
                os.link(folder / ("idx-" + source["space"]) / file, directory / prefix / file)
    frames = sum(row[5] for row in rows)
    require(len(entries) == PROFILES_USED[profile], "Unexpected segment count")
    gic = catalog(entries)

    def check(name, data):
        if initialize:
            with (directory / name).open("xb") as output:
                output.write(data)
        if directory is not None:
            require(_exact(directory / name, len(data)) == data, f"Image mismatch {name}")

    if directory is not None:
        for e in entries:
            image = _exact(directory / prefix / (e.digest.hex() + ".gix"), e.size)
            require(image[-32:] == e.digest == sha256(memoryview(image)[:-32]).digest(), "Changed stable GIX")

    expected = []
    prior = bytes(32)
    for step, pack in enumerate([None, *additions(profile)[:steps]]):
        if pack:
            rows.append(_row(pack))
            entry, image = segment(2, [pack])
            entries = (replace(entry, level=0), *entries)
            check(prefix + entry.digest.hex() + ".gix", image)
            gic = catalog(entries, gic[-32:])
        root = seal(struct.pack("<8sHH4xI44x", b"CSROOT01", 1, 64, len(rows)) +
                    b"".join(ROW.pack(*r) for r in sorted(rows)))
        gen = seal(struct.pack("<8sHHH2xQ8x", b"CSREPG01", 1, 160, int(step > 0), step + 1) +
                   prior + root[-32:] + gic[-32:] + bytes.fromhex(space))
        prior = gen[-32:]
        check(prefix + gic[-32:].hex() + ".gic", gic)
        check(root[-32:].hex() + ".root", root)
        check(prior.hex() + ".gen", gen)
        expected.append(dict(generation=prior.hex(), root=root[-32:].hex(), catalog=gic[-32:].hex(),
                             gixBytes=sum(e.size for e in entries), locations=frames + 2 * step))

    check("ref-main.head", seal(struct.pack("<8sHH4xQ8x", b"CSREF001", 1, 96, steps + 1) +
                               sha256(b"main").digest() + prior))
    if directory is not None:
        for _, _, identity, digest, size, _ in rows:
            require(sha256(_exact(directory / (identity.hex() + ".pack"), size)).digest() == digest, "Changed pack")
    return expected


def plan(pairs):
    for profile in PROFILES_USED:
        for pair in range(pairs):
            for lane in LANES[::-1] if pair % 2 else LANES:
                yield profile, pair, lane


def decision(runs):
    # Median within a launch order and phase, never mix a cold writer with an admitted one.
    comparisons = []
    for profile in PROFILES_USED:
        for parity in (0, 1):
            for phase, steps in (("first", (0,)), ("warm", (1, 2))):
                times = {lane: median(r["samples"][i]["ms"] for r in runs for i in steps
                                     if r["profile"] == profile and r["pair"] % 2 == parity and r["lane"] == lane)
                         for lane in LANES}
                comparisons.append(dict(profile=profile, firstLane=LANES[parity], phase=phase, ms=times))
    better = {(r["profile"], r["firstLane"], r["phase"]) for r in comparisons
              if r["ms"]["candidate"] < r["ms"]["parent"]}
    first_loss = [r["profile"] for r in comparisons if r["phase"] == "first" and
                  r["ms"]["candidate"] > r["ms"]["parent"]]
    peak = max(max(r["exitPeak"], *(max(s["peak"], s["rss"]) for s in r["samples"])) for r in runs)
    adopt = (peak <= 1 << 30 and len(first_loss) == len(set(first_loss)) and
             all((p, lane, "warm") in better for p in PROFILES_USED for lane in LANES))
    return dict(comparisons=comparisons, peakBytes=peak, screen="ADOPT" if adopt else "DEFER")


def audit(data):
    require(fingerprint(REFERENCE) == data["reference"] == REFERENCE_PIN, "Reference data changed")
    date = datetime.fromisoformat(data["startedUtc"])
    require(datetime.fromisoformat(data["finishedUtc"]) > date and data["cpuId"] >= 0, "Clock or affinity")
    require(len(data["commit"]) == 40 and bytes.fromhex(data["commit"]).hex() == data["commit"]
            and len(data["sequence"]) == 3 and data["sequence"].isascii() and data["sequence"].isdigit()
            and data["experiment"] == EXPERIMENT and data["issues"] == [11, 139] and data["dirty"] is False
            and data["runId"] == f"{EXPERIMENT}/RUN-{date:%Y%m%d}-{data['sequence']}-{data['commit'][:7]}-linux-x64"
            and data["parent"] == BASE and is_hash(data["parentSha256"])
            and all(is_hash(data["binariesSha256"][file]) for file in (ASSEMBLY, DLL.name))
            and data["parentSha256"] != data["binariesSha256"][ASSEMBLY], "Run identity")
    definition = data["sourceSha256"]
    require(all(is_hash(v) for v in definition.values()) and set(definition) == set(files()) and
            sha256(json.dumps(definition, sort_keys=True).encode()).hexdigest() == data["definitionSha256"],
            "Experiment fingerprint")
    require(data["pairs"] in (2, 4) and set(data["seeds"]) == set(PROFILES_USED), "Plan")
    for profile, seed in data["seeds"].items():
        require(seed["expected"] == witness(profile, seed, seeds=data["seeds"]), "Independent generation witness")
        require(seed["added"] == [p["sha256OfSuppliedImage"] for p in additions(profile)], "Addition pins")
    for (profile, pair, lane), run in zip(plan(data["pairs"]), data["runs"], strict=True):
        require((profile, pair, lane) == (run["profile"], run["pair"], run["lane"]) and run["exitPeak"] > 0
                and run["runtime"] == data["runs"][0]["runtime"] and run["verified"] is True, "Worker provenance")
        for seq, (s, expected) in enumerate(zip(run["samples"], data["seeds"][profile]["expected"][1:],
                                                strict=True), 2):
            cost(s)
            require(s["sequence"] == seq and s["generation"] == expected["generation"], "Wrong accepted head")
            require(all(s[k] >= 0 for k in PHASES) and
                    isclose(s["ms"], sum(s[k] for k in PHASES), abs_tol=0.001), "Publication phase accounting")
            require(min(s["peak"], s["rss"], s["wchar"]) > 0 and s["rchar"] >= expected["gixBytes"], "I/O or RSS")
    require(data["decision"] == decision(data["runs"]), "Decision differs")
    return data["decision"]


def verify_source(data):
    """Match the recorded file fingerprints to the actual measured commit, even after subsequent edits."""
    for name in files():
        path = (LAB / name).resolve().relative_to(REPO)
        spec = f"{data['commit']}:{path.as_posix()}"
        body = subprocess.check_output(["git", "show", spec], cwd=REPO)
        require(sha256(body).hexdigest() == data["sourceSha256"][name], f"Source mismatch {name}")


def clone_file(src, dst):
    if Path(src).suffix in (".head", ".lock"):
        shutil.copyfile(src, dst)
    else:
        os.link(src, dst)


def run(root, args):
    require(command("git", "-C", args.parent, "rev-parse", "HEAD") == BASE and
            not command("git", "-C", args.parent, "status", "--porcelain"), "Expected clean control checkout")
    os.sched_setaffinity(0, {args.cpu})
    data = metadata(EXPERIMENT, args.sequence, [11, 139], files())
    require(not data["dirty"] and fingerprint(REFERENCE) == REFERENCE_PIN, "Use a clean source revision")
    require(not root.is_relative_to(REPO) and not root.is_relative_to(args.parent.resolve()),
            "Write outside both checkouts")
    root.mkdir(parents=True)
    control = root / "control"
    shutil.copytree(BIN, control)
    shutil.copyfile(args.parent / "src/ChunkShift.Repository/bin/Release/net10.0" / ASSEMBLY, control / ASSEMBLY)
    require(fingerprint(control / DLL.name) == fingerprint(DLL) and
            fingerprint(control / ASSEMBLY) != fingerprint(BIN / ASSEMBLY), "Control substitution")
    for binary, commit in ((DLL, data["commit"]), (BIN / ASSEMBLY, data["commit"]), (control / ASSEMBLY, BASE)):
        require(("+" + commit).encode() in binary.read_bytes(), f"Rebuild {binary} at {commit}")
    data.update(sequence=args.sequence, cpuId=args.cpu, pairs=args.pairs, parent=BASE, reference=REFERENCE_PIN,
                parentSha256=fingerprint(control / ASSEMBLY), seeds={}, runs=[])
    for profile in PROFILES_USED:
        source, directory = args.packs / profile, root / profile
        if profile == "combined":
            seed = dict(space=os.urandom(32).hex())
        else:
            paths = [source / f"{i}.pack" for i in range(PROFILES[profile][0])]
            require(pack_fingerprint(paths) == INPUT[profile], "Wrong pack corpus")
            space = worker(DLL, "repo-append-trial", "seed", profile, source, directory)["space"]
            pin = original(profile)["catalog"]
            gic = (directory / ("idx-" + space) / (pin + ".gic")).read_bytes()
            seed = dict(packs=[[fingerprint(p), p.stat().st_size] for p in paths], space=space, gic=gic.hex())
        new = root / (profile + "-add")
        new.mkdir()
        for i, p in enumerate(additions(profile)):
            (new / f"{i}.pack").write_bytes(_pack_bytes(p))
        seed["added"] = [p["sha256OfSuppliedImage"] for p in additions(profile)]
        seed["expected"] = witness(profile, seed, seeds=data["seeds"])
        witness(profile, seed, directory, 0, seeds=data["seeds"], initialize=profile == "combined")
        if profile == "combined":
            scrub = worker(DLL, "repo-check", directory, "main", "-")
            require(scrub["locations"] == seed["expected"][0]["locations"] and
                    scrub["generation"] == seed["expected"][0]["generation"], "Combined seed scrub")
        data["seeds"][profile] = seed

    for profile, pair, lane in plan(args.pairs):
        target = root / f"{profile}-{pair}-{lane}"
        shutil.copytree(root / profile, target, copy_function=clone_file)
        result = worker(control / DLL.name if lane == "parent" else DLL, "repo-append-trial",
                        "run", profile, root / (profile + "-add"), target)
        data["runs"].append(dict(profile=profile, pair=pair, lane=lane, **result))
        (root / "workers.json").write_text(json.dumps(data) + "\n")
        require(witness(profile, data["seeds"][profile], target, seeds=data["seeds"]) ==
                data["seeds"][profile]["expected"],
                "Persisted objects differ")
        data["runs"][-1]["verified"] = True
        print(profile, pair, lane, [round(s["ms"], 2) for s in result["samples"]], flush=True)

    for profile in ("mixed", "ceiling"):
        paths = [args.packs / profile / f"{i}.pack" for i in range(PROFILES[profile][0])]
        require(pack_fingerprint(paths) == INPUT[profile], "Source corpus changed")
    data.update(finishedUtc=datetime.now(timezone.utc).isoformat(), decision=decision(data["runs"]))
    (root / "results.json").write_text(json.dumps(data) + "\n")
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--audit", action="store_true")
    parser.add_argument("--verify-source", action="store_true")
    parser.add_argument("--packs", type=Path)
    parser.add_argument("--parent", type=Path)
    parser.add_argument("--cpu", type=int)
    parser.add_argument("--pairs", choices=(2, 4), type=int, default=2)
    parser.add_argument("--sequence", default="001")
    options = parser.parse_args()
    path = options.directory.resolve()
    if options.audit:
        result = json.loads((path if path.is_file() else path / "results.json").read_bytes())
    else:
        if options.parent is None or options.packs is None or options.cpu is None:
            parser.error("Provide --parent, --packs and --cpu for a new run")
        require(len(options.sequence) == 3 and options.sequence.isascii() and options.sequence.isdigit(), "Sequence")
        result = run(path, options)
    verdict = audit(result)
    if options.verify_source or not options.audit:
        verify_source(result)
    print(json.dumps(verdict, indent=2))
