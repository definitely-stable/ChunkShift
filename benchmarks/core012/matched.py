"""Use identical scanned records and a bounded copying sink for writer A/B/C."""
import argparse
from datetime import datetime, timezone
from itertools import product
import json
import math
from pathlib import Path
import platform
import re
from statistics import median
import subprocess
import sys

from evaluate import interval
from hosts import HERE, INPUTS, REPO, require, sha, write
from records import PROJECT, canonical, checked_build

PROTOCOL = REPO / "docs/benchmarks/CORE012-WRITER-OUTPUT.md"
BATCH = {1: {"ready": 8192, "create": 512}, 384: {"ready": 512, "create": 2}}
SUITES = {"blake3": "chunkshift.blake3-256.v1", "sha256": "chunkshift.sha256.v1"}
WITNESS = ("Count", "CallsPerSession", "BytesPerSession", "ContentLength", "ChunkBlockCount",
           "InputSha256", "ManifestId", "FileDigest", "Sha256")


def schedule(pilot=False):
    for size, suite, index in product(BATCH, SUITES, (0, 1)):
        order = list(product(("ready", "create"), "ABC"))
        for block in range(1 if pilot else 10):
            for mode, lane in (order if block % 2 == 0 else reversed(order)):
                yield dict(size=size, suite=suite, bidx=index, block=block, mode=mode, lane=lane,
                           sessions=0 if pilot else BATCH[size][mode])


def validate(spec, job, row):
    size, mode, count = job["size"], job["mode"], job["sessions"]
    filename = f"seq-{size}.bin"
    n = row["Count"]
    require(row["Input"] == filename and
            [row["ContentLength"], row["InputSha256"].lower()] == spec["inputs"][filename] and
            row["ContentLength"] == size << 20 and row["CheckedBytes"] is True, "wrong input or missing witness")
    require((1 <= n <= 64 if size == 1 else n > 4096) and row["PairPeriod"] == n and
            row["ChunkBlockCount"] == (n + 4095) // 4096, "wrong block count")
    require(row["Runtime"] == spec["runtime"] and row["ProcessorCount"] == 4 and
            row["Architecture"] == "X64" and row["RunId"] == spec["run"], "different runtime or identity")
    require(row["Mode"] == mode and row["Sessions"] == count and row["Bidx"] == bool(job["bidx"]) and
            row["Suite"] == SUITES[job["suite"]] and row["Warmup"] == min(count, 8 if mode == "ready" else 1),
            "different endpoint")
    require(row["CallsPerSession"] > 0 and row["BytesPerSession"] > 36 * n and
            all(re.fullmatch("[0-9A-Fa-f]{64}", row[k]) for k in ("ManifestId", "FileDigest", "Sha256")),
            "invalid output")
    statistics = ("CpuSeconds", "WallSeconds", "AllocatedBytes", "IdleSeconds")
    if count == 0:
        require(row["IdleMs"] == 0 and all(row[k] is None for k in (*statistics, "Before", "After", "Idle")),
                "pilot must be untimed")
    else:
        require(all(math.isfinite(row[k]) and row[k] > 0 for k in statistics) and
                row["IdleMs"] == 1000 and row["IdleSeconds"] >= 0.99 and
                all(row[k]["Rss"] > 0 for k in ("Before", "After", "Idle")), "invalid observation")


def per_session(row, field):
    return row[field] / row["Sessions"]


def describe(rows):
    measures = {name: [per_session(r, name) for r in rows] for name in
                ("CpuSeconds", "WallSeconds", "AllocatedBytes")}
    measures.update(PeakRss=[r["After"]["PeakRss"] for r in rows], IdleRss=[r["Idle"]["Rss"] for r in rows])
    for name in ("Gen0", "Gen1", "Gen2"):
        measures[name] = [r["After"][name] - r["Before"][name] for r in rows]
    return {name: dict(p50=median(values), p95=max(values)) for name, values in measures.items()}


def contrast(left, right):
    pairs = list(zip(left, right, strict=True))
    require(len(pairs) == 10, "missing matched blocks")
    return dict(wall=interval([per_session(b, "WallSeconds") / per_session(a, "WallSeconds") for a, b in pairs]),
                cpu=interval([per_session(b, "CpuSeconds") / per_session(a, "CpuSeconds") for a, b in pairs]),
                saved=interval([per_session(a, "AllocatedBytes") - per_session(b, "AllocatedBytes")
                                for a, b in pairs]))


def analyze(spec, samples):
    pilot = spec["pilot"]
    require(spec["tfm"] in ("net8.0", "net10.0") and spec["n"] == (1 if pilot else 10) and
            set(spec["graphs"]) == set("ABC") and spec["runtime"] == runtime(spec["tfm"]) and
            spec["sdk"] == "10.0.405", "wrong matched series")
    groups = {}
    for job, (observed, row) in zip(schedule(pilot), samples, strict=True):
        require(job == observed, "wrong matched block or order")
        validate(spec, job, row)
        key = job["size"], job["suite"], job["bidx"]
        group = groups.setdefault(key, {})
        group.setdefault(job["mode"] + job["lane"], []).append(row)
    checks = {}
    result = []
    for (size, suite, bidx), arms in groups.items():
        witness = {k: arms["readyA"][0][k] for k in WITNESS}
        require(all(row[k] == v for rows in arms.values() for row in rows
                    for k, v in witness.items()), "different CSM output")
        logical = (witness["Count"], witness["ManifestId"])
        require(checks.setdefault((size, suite), logical) == logical, "BIDX changed identity")
        entry = dict(size=size, suite=suite, bidx=bidx, witness=witness)
        if not pilot:
            pairs = [(mode + a, mode + b) for mode in ("ready", "create") for a, b in ("AB", "BC")]
            pairs.extend(("create" + letter, "ready" + letter) for letter in "ABC")
            entry.update(lanes={k: describe(v) for k, v in arms.items()},
                         costs={a + "/" + b: contrast(arms[a], arms[b]) for a, b in pairs})
        result.append(entry)
    if not pilot:
        require([dict(size=g["size"], suite=g["suite"], bidx=g["bidx"], witness=g["witness"])
                 for g in result] == spec["pilotWitness"], "pilot witness changed")
    return result


def runtime(tfm):
    return {"net8.0": ".NET 8.0.34", "net10.0": ".NET 10.0.16"}[tfm]


def identity(args):
    graphs, lanes = checked_build(args.build)
    require(lanes == "ABC", "need all writer builds")
    for graph in graphs.values():
        for path, digest in graph["harness"].items():
            file = "WriterLab.csproj.in" if path == "WriterLab.csproj" else path
            require(sha(REPO / PROJECT / file) == digest, f"unmatched source: {file}")
    inputs = {n: v for n, v in canonical(INPUTS).items() if n in ("seq-1.bin", "seq-384.bin")}
    for name, (size, digest) in inputs.items():
        source = args.corpus / name
        require(source.stat().st_size == size and sha(source) == digest, "changed input")
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO, text=True).strip()
    require(not subprocess.check_output(["git", "status", "--porcelain"], cwd=REPO), "dirty source tree")
    sdk = subprocess.check_output(["dotnet", "--version"], text=True).strip()
    require(sdk == "10.0.405" and platform.system() == "Linux" and platform.machine() == "x86_64", "wrong host")
    methods = {p.name: sha(p) for p in (PROTOCOL, HERE / "matched.py", HERE / "records.py", HERE / "evaluate.py")}
    return dict(commit=commit, tfm=args.tfm, sdk=sdk, graphs=graphs, inputs=inputs, methods=methods,
                runtime=runtime(args.tfm), machine=platform.platform(), rid="linux-x64", python=sys.version)


def collect(args):
    out = args.out
    fixed = identity(args)
    pilot = args.action == "pilot"
    now = datetime.now(timezone.utc)
    run = f'CORE011-CSM-004/RUN-{now:%Y%m%d}-{args.number:03d}-{fixed["commit"][:7]}-linux-x64'
    spec = dict(**fixed, matched=True, command=sys.argv, started=now.isoformat(), run=run,
                n=1 if pilot else 10, pilot=pilot)
    if not pilot:
        prior = canonical(args.pilot / "spec.json")
        seal = canonical(args.pilot / "complete.json")
        require(all(v == prior[k] for k, v in fixed.items()) and prior["pilot"] and prior["run"] != run
                and seal["sha256"] == sha(args.pilot / "samples.jsonl") and
                seal["spec"] == sha(args.pilot / "spec.json"), "pilot not bound to this build")
        samples = [json.loads(v) for v in (args.pilot / "samples.jsonl").read_bytes().splitlines()]
        spec.update(pilotRun=prior["run"], pilotWitness=analyze(prior, samples))
    out.mkdir(parents=True)
    write(out / "spec.json", spec)
    with (out / "samples.jsonl").open("x", encoding="utf-8") as stream:
        for i, job in enumerate(schedule(pilot)):
            print(datetime.now(timezone.utc).isoformat(), i, job, flush=True)
            binary = args.build / job["lane"] / PROJECT / f"bin/Release/{args.tfm}/ChunkShift.Benchmarks.dll"
            cmd = ["dotnet", str(binary), "matched", str(args.corpus / f'seq-{job["size"]}.bin'),
                   job["mode"], job["suite"], str(job["bidx"]), str(job["sessions"]), run]
            row = json.loads(subprocess.check_output(cmd))
            print(json.dumps([job, row], allow_nan=False), file=stream, flush=True)
            validate(spec, job, row)
    data = [json.loads(v) for v in (out / "samples.jsonl").read_bytes().splitlines()]
    write(out / "summary.json", analyze(spec, data))
    write(out / "complete.json", dict(ended=datetime.now(timezone.utc).isoformat(), count=len(data),
                                     sha256=sha(out / "samples.jsonl"), spec=sha(out / "spec.json")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("pilot", "measure"))
    for name in ("build", "corpus", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--tfm", required=True, choices=["net8.0", "net10.0"])
    parser.add_argument("--number", type=int, required=True)
    parser.add_argument("--pilot", type=Path, help="directory of the completed pilot for this framework")
    args = parser.parse_args()
    if not 1 <= args.number <= 999 or (args.action == "measure") != bool(args.pilot):
        parser.error("use a new three-digit run number and supply --pilot for measurements only")
    collect(args)
