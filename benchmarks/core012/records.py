"""Measure ready ID/length pairs independently of input chunking and file I/O."""
import argparse
from datetime import datetime, timezone
from itertools import product
import json
import math
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys

from evaluate import interval, median
from hosts import HERE, REPO, require, sha, write
from pack import delta

PROJECT = Path("benchmarks/experiments/core012-writer")
ENCODER = "src/ChunkShift/Manifest/CsmEncoderSession.cs"
# Timed sessions within one process are a batch. Each arm gets ten processes.
SESSIONS = {64: 8192, 65: 8192, 4096: 512, 1_000_000: 4}


def canonical(path):
    return json.loads(path.read_bytes())


def setup(out, packs, feed, lanes):
    out.mkdir(parents=True)
    reference = canonical(packs / "na/sources.json")
    graphs = {}
    for lane, name in zip(lanes, ("na", "b", "c"), strict=False):
        root = out / lane
        sources = canonical(packs / name / "sources.json")
        source = packs / name / "source"
        require(sources["base"] == reference["base"], "different product sources")
        changes = delta(reference["outputs"], sources["outputs"])
        if lane == "A":
            require(not changes, "unexpected A")
        else:
            writer = canonical(packs / name / "writer.json")
            require(writer["patch"] == sha(REPO / PROJECT / f"{lane}.patch") and
                    writer["changes"] == changes and list(changes) == [ENCODER], "writer drift")
        for path, digest in sources["outputs"].items():
            require(sha(source / path) == digest, f"source drift: {path}")
            target = root / path
            target.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(source / path, target)
        lab = root / PROJECT
        lab.mkdir(parents=True)
        for file in (REPO / PROJECT).glob("*.cs"):
            shutil.copyfile(file, lab / file.name)
        shutil.copyfile(REPO / PROJECT / "WriterLab.csproj.in", lab / "WriterLab.csproj")
        cmds = [["dotnet", "restore", PROJECT, "--source", feed],
                ["dotnet", "build", PROJECT, "-c", "Release", "--no-restore"]]
        with (root / "build.log").open("xb") as log:
            for cmd in cmds:
                subprocess.run([*cmd, "-m:1", "--disable-build-servers"], cwd=root,
                               stdout=log, stderr=subprocess.STDOUT, check=True)
        graphs[lane] = dict(base=sources["base"], inputs=sha(packs / name / "sources.json"),
                            encoder=sha(root / ENCODER), assets=sha(lab / "obj/project.assets.json"),
                            harness={p.name: sha(p) for p in lab.glob("*.*") if p.is_file()},
                            binaries={p.relative_to(lab).as_posix(): sha(p) for p in (lab / "bin").rglob("*")
                                      if p.suffix in (".dll", ".json")})
    write(out / "builds.json", graphs)


def schedule(lanes, count):
    for (records, sessions), suite, bidx in product(SESSIONS.items(), ("blake3", "sha256"), (0, 1)):
        for block in range(count):
            for lane in (lanes if block % 2 == 0 else lanes[::-1]):
                yield dict(lane=lane, block=block, records=records, sessions=sessions, suite=suite, bidx=bidx)


def analyze(spec, samples):
    n = spec["n"]
    require(n == 10 and spec["lanes"] in ("AB", "ABC"), "unrecognized writer protocol")
    require(spec["tfm"] in ("net8.0", "net10.0"), "unsupported runtime")
    groups = {}
    environment = None
    for job, (observed, row) in zip(schedule(spec["lanes"], n), samples, strict=True):
        require(observed == job, "wrong order")
        runtime = (row["Runtime"], row["Architecture"], row["ProcessorCount"])
        if environment is None:
            environment = runtime
        require(runtime == environment and runtime[0].startswith(".NET " + spec["tfm"][3:] + ".")
                and spec["run"].endswith("-" + runtime[1].lower()) and runtime[2] > 0,
                "wrong runtime or processor settings")
        require(all(re.fullmatch("[0-9a-f]{64}", row[k]) for k in ("ManifestId", "FileDigest")),
                "missing digest")
        key = (job["records"], job["suite"], job["bidx"])
        require(row["RunId"] == spec["run"] and row["Count"] == job["records"] and
                row["Sessions"] == job["sessions"] and row["Bidx"] == bool(job["bidx"]) and
                row["Suite"] == f'chunkshift.{job["suite"]}{"-256" if job["suite"] == "blake3" else ""}.v1'
                and row["Warmup"] == min(job["sessions"], 8) and row["PairPeriod"] == 8193,
                "changed work")
        require(all(math.isfinite(row[k]) and row[k] > 0 for k in
                    ("AllocatedBytes", "CpuSeconds", "WallSeconds", "BytesPerSession", "CallsPerSession",
                     "ContentLength")) and row["Idle"]["Rss"] > 0,
                "invalid observation")
        require(row["IdleMs"] == 1000 and row["ChunkBlockCount"] == (job["records"] + 4095) // 4096,
                "idle or block count drift")
        arms = groups.setdefault(key, {arm: [] for arm in spec["lanes"]})
        arms[job["lane"]].append(row)
    checks = ("CallsPerSession", "BytesPerSession", "ContentLength", "ChunkBlockCount", "ManifestId",
              "FileDigest")
    for (count, suite, bidx), arms in groups.items():
        require(len({tuple(row[k] for k in checks) for arm in arms.values() for row in arm}) == 1,
                "writer output or runtime mismatch")
        pairs = {}
        for a, b in zip(spec["lanes"], spec["lanes"][1:]):
            same = list(zip(arms[a], arms[b], strict=True))
            pairs[a + "/" + b] = dict(
                speed=interval([x["WallSeconds"] / y["WallSeconds"] for x, y in same]),
                cpu=interval([y["CpuSeconds"] / x["CpuSeconds"] for x, y in same]),
                saved=interval([(x["AllocatedBytes"] - y["AllocatedBytes"]) / x["Sessions"] for x, y in same]),
                idle=interval([y["Idle"]["Rss"] - x["Idle"]["Rss"] for x, y in same]))
        metrics = {}
        for name, lane in arms.items():
            times = [r["WallSeconds"] / r["Sessions"] for r in lane]
            metrics[name] = dict(p50=median(times), descriptiveP95=max(times),
                                 cpu=median(r["CpuSeconds"] / r["Sessions"] for r in lane),
                                 bytes=median(r["AllocatedBytes"] / r["Sessions"] for r in lane),
                                 gen2=median(r["After"]["Gen2"] - r["Before"]["Gen2"] for r in lane))
        yield dict(count=count, suite=suite, bidx=bidx, n=n, pairs=pairs, lanes=metrics)


def checked_build(root):
    graphs = canonical(root / "builds.json")
    lanes = "".join(sorted(graphs))
    require(lanes in ("AB", "ABC"), "unrecognized arms")
    for lane, graph in graphs.items():
        base = root / lane / PROJECT
        require(sha(root / lane / ENCODER) == graph["encoder"] and
                sha(base / "obj/project.assets.json") == graph["assets"], "stale encoder or assets")
        for path, digest in (graph["binaries"] | graph["harness"]).items():
            require(sha(base / path) == digest, f"stale writer: {path}")
    return graphs, lanes


def collect(args):
    out, root = args.out, args.build
    out.mkdir(parents=True)
    graphs, lanes = checked_build(root)
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO, text=True).strip()
    require(not subprocess.check_output(["git", "status", "--porcelain"], cwd=REPO), "dirty source tree")
    now = datetime.now(timezone.utc)
    rid = subprocess.check_output(["dotnet", "--info"], text=True).split("RID:")[1].split()[0]
    run = f"CORE011-CSM-004/RUN-{now:%Y%m%d}-{args.number:03d}-{commit[:7]}-{rid}"
    spec = dict(run=run, commit=commit, started=now.isoformat(), machine=platform.platform(), rid=rid,
                graphs=graphs, lanes=lanes, n=10, tfm=args.tfm, command=sys.argv, python=sys.version,
                sdk=subprocess.check_output(["dotnet", "--version"], text=True).strip(),
                methods={name: sha(HERE / name) for name in ("records.py", "evaluate.py")})
    write(out / "spec.json", spec)
    with (out / "samples.jsonl").open("x", encoding="utf-8") as samples:
        for i, job in enumerate(schedule(lanes, spec["n"])):
            print(datetime.now(timezone.utc).isoformat(), i, job, flush=True)
            app = root / job["lane"] / PROJECT / f"bin/Release/{args.tfm}/ChunkShift.Benchmarks.dll"
            cmd = ["dotnet", str(app), "measure", str(job["records"]), job["suite"],
                   str(job["bidx"]), str(job["sessions"]), run]
            data = subprocess.check_output(cmd)
            print(json.dumps([job, json.loads(data)], allow_nan=False), file=samples, flush=True)
    write(out / "complete.json", dict(ended=datetime.now(timezone.utc).isoformat(),
                                     sha256=sha(out / "samples.jsonl"), spec=sha(out / "spec.json")))
    rows = [json.loads(row) for row in (out / "samples.jsonl").read_bytes().splitlines()]
    write(out / "summary.json", list(analyze(spec, rows)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="action", required=True)
    prepare = modes.add_parser("prepare")
    for field in ("packs", "feed", "build"):
        prepare.add_argument("--" + field, type=Path, required=True)
    prepare.add_argument("--with-c", action="store_true")
    measure = modes.add_parser("measure")
    measure.add_argument("--out", type=Path, required=True)
    measure.add_argument("--build", type=Path, required=True)
    measure.add_argument("--tfm", required=True, choices=["net8.0", "net10.0"])
    measure.add_argument("--number", type=int, required=True)
    args = parser.parse_args()
    if args.action == "prepare":
        setup(args.build, args.packs, args.feed.resolve(), "ABC" if args.with_c else "AB")
    else:
        if not 1 <= args.number <= 999:
            parser.error("choose a fresh run sequence")
        collect(args)
