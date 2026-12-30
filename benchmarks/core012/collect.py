"""Collect a single measurement group. No aggregation or background builds."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys

import hosts
from hosts import HERE, REPO, require, sha, write, packages
import matrix
import sequence

EXPERIMENTS = {
    "hash": ["CORE011-HASH-001"],
    "scanner": ["CORE011-SCAN-002", "CORE011-SCAN-003"],
    "dispatch": ["CORE011-SCAN-002"],
    "verify": ["CORE-VERIFY-004"],
    "workers": ["CORE-VERIFY-004"],
    "clear": ["CORE011-SCAN-005"],
    "hygiene": ["CORE011-SCAN-005"],
    "writer": ["CORE011-CSM-004"],
    "small": ["CORE011-CSM-004"],
    "encoder": ["CORE011-CSM-004"],
    "pair": ["CORE012-PAIR-001"],
    "patch": ["CORE012-PAIR-001"],
}


def check_host(path, tfm, control):
    graph = json.loads((path / "host.json").read_bytes())
    require(graph["inputs"] == hosts.inputs(), f"stale pilot: {path.name}")
    verified = json.loads((path / f"qualified-{tfm}.json").read_bytes())
    require(len(verified["records"]) == 36 and verified["records"] == control,
            f"missing matching pilot: {path.name}")
    packages.check_runtime(tfm, hosts.binary(path, tfm), verified["runtime"], graph["expected"][tfm])
    graph["pilotRuntime"] = verified["runtime"]
    graph["archives"] = json.loads((path / "packages.json").read_bytes())
    return graph


def check_processors(group, cpus):
    if group == "workers":
        require(cpus >= 4, "worker caps need at least four available CPUs")
    if group in ("verify", "hygiene"):
        require(cpus >= 2, "verification comparisons require a multi-CPU host")


def check_sequence(pair, commit, group, blocks):
    require(group in ("verify", "patch", "pair") and pair["revision"] == commit and
            pair.get("sequential") is True and pair["integrity"] and pair["cleanup"] and
            not pair["io"] and not pair["dispatch"] and
            pair["blake"] == "3.0.2" and pair["zstd"] == "0.8.8" and pair["clearing"] == "none"
            and pair.get("writer", "a") == "a", "unexpected sequential control")
    if group == "verify":
        require(blocks == sequence.BLOCKS, "sequential verification requires thirty blocks")


def check_encoders(graphs, commit):
    require(set(graphs) == {"selected", "b", "c"}, "wrong encoder arms")
    versions = set()
    for lane, writer in (("selected", "a"), ("b", "b"), ("c", "c")):
        pair = graphs[lane]["pair"]
        require(pair.get("writer", "a") == writer and pair["revision"] == commit and pair["cleanup"]
                and not (pair["io"] or pair["dispatch"] or pair["integrity"]) and pair["clearing"] == "none"
                and pair["blake"] == "3.0.2" and pair["zstd"] == "0.8.8", "unisolated encoder comparison")
        versions.add(pair["version"])
    require(len(versions) == 3, "reused encoder package version")


def collect(args):
    hosts.verify_inputs(args.corpus)
    root = args.out
    root.mkdir(parents=True)
    require(args.n >= 10, "qualification requires ten complete pairs")
    require(re.fullmatch("[a-z][a-z0-9-]*", args.selected) and args.selected != "published", "bad candidate")
    require(1 <= args.number <= 999, "bad run number")
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO, text=True).strip()
    require(not subprocess.check_output(["git", "status", "--porcelain"], cwd=REPO), "dirty source tree")
    spec = dict(group=args.group, tfm=args.tfm, selected=args.selected, n=args.n)
    jobs = list(matrix.schedule(spec))
    control = json.loads((args.hosts / "published/qualified-net8.0.json").read_bytes())["records"]
    graphs = {name: check_host(args.hosts / name, args.tfm, control)
              for name in sorted({job["lane"] for job in jobs})}
    runtimes = [graph["pilotRuntime"] for graph in graphs.values()]
    rid = runtimes[0]["rid"]
    require(all((r["rid"], r["cpus"], r["avx2"], r["runtime"]) ==
                (rid, runtimes[0]["cpus"], runtimes[0]["avx2"], runtimes[0]["runtime"]) for r in runtimes),
            "different environments")
    if args.group in ("scanner", "dispatch"):
        require(not rid.endswith("-x64") or runtimes[0]["avx2"], "factorial needs AVX2 on x64")
    if args.group == "dispatch":
        settings = graphs[args.selected]["pair"]
        control = graphs["scalar"]["pair"]
        require(all(control[k] == settings[k] for k in ("blake", "zstd", "io", "integrity", "cleanup"))
                and not control["dispatch"] and settings["dispatch"] and not settings["io"] and not settings["integrity"]
                and settings["blake"] == "3.0.2", "unisolated dispatch")
    check_processors(args.group, runtimes[0]["cpus"])
    sequential = [g["pair"] for g in graphs.values() if g["pair"].get("sequential")]
    if sequential:
        require(len(sequential) == 1 and graphs[args.selected]["pair"] == sequential[0],
                "expected one sequential candidate")
        check_sequence(sequential[0], commit, args.group, args.n)
    if args.group == "encoder":
        check_encoders(graphs, commit)
    if args.group == "hygiene":
        for lane, policy in ((args.selected, "none"), ("wipeall", "full"), ("wipeprefix", "touched")):
            pair = graphs[lane]["pair"]
            require(pair["integrity"] and pair["cleanup"] and not pair["io"] and not pair["dispatch"] and
                    pair["blake"] == "3.0.2" and pair["zstd"] == "0.8.8" and
                    pair.get("clearing", "none") == policy, "unisolated buffer return")
    if args.group not in ("pair", "patch"):
        require(len({g["pair"].get("revision") for g in graphs.values()}) == 1, "different bases")
    begun = datetime.now(timezone.utc)
    ids = [f"{e}/RUN-{begun:%Y%m%d}-{args.number:03d}-{commit[:7]}-{rid}" for e in EXPERIMENTS[args.group]]
    paths = [HERE / "hosts.py", HERE / "collect.py", HERE / "matrix.py", HERE / "pack.py",
             HERE / "evaluate.py", packages.SOURCE / "packages.py",
             REPO / "docs/benchmarks/CORE012-PAIR-PROTOCOL.md"]
    if args.group == "hygiene":
        paths.extend([HERE / "hygiene.py", REPO / "docs/benchmarks/CORE012-BUFFER-RETURN.md"])
    if args.group == "dispatch":
        paths.extend([HERE / "compose.py", REPO / "docs/benchmarks/CORE012-SECONDARY-PROTOCOL.md"])
    if args.group == "encoder":
        paths.extend([HERE / "compose.py", HERE / "qualify.py", REPO / "docs/benchmarks/CORE012-WRITER-PACKAGES.md"])
        paths.extend(REPO / "benchmarks/experiments/core012-writer" / f"{arm}.patch" for arm in "BC")
    if sequential:
        paths.extend([HERE / "compose.py", HERE / "qualify.py", HERE / "sequence.py",
                      REPO / "docs/benchmarks/CORE012-SEQUENTIAL-VERIFY.md",
                      sequence.EXPERIMENT / "sequence.patch", sequence.EXPERIMENT / "tests.patch"])
    spec.update(started=begun.isoformat(), commit=commit, runs=ids, rid=rid, graphs=graphs,
                count=len(jobs), inputs=hosts.inputs(),
                scripts={p.name: sha(p) for p in paths},
                machine=platform.platform(), python=sys.version, command=sys.argv,
                sdk=subprocess.check_output(["dotnet", "--version"], text=True).strip(),
                env={k: v for k, v in os.environ.items()
                     if k.upper().startswith(("DOTNET_PROCESSOR", "DOTNET_ENABLE", "DOTNET_TIERED", "COMPLUS_"))})
    write(root / "spec.json", spec)
    write(root / "schedule.json", jobs)
    print(*ids, flush=True)
    with (root / "samples.jsonl").open("x", encoding="utf-8") as samples:
        for i, job in enumerate(jobs):
            label = f"{i:04d}-{job['case']}-{job['suite']}-{job['arm']}"
            print(datetime.now(timezone.utc).isoformat(), label, flush=True)
            lane = job["lane"]
            actual, result = hosts.execute(args.hosts / lane, args.tfm, args.corpus, job["work"],
                                           root / label, suite=job["suite"], repeat=job["repeat"])
            require(actual == graphs[lane]["pilotRuntime"], f"changed runtime in {label}")
            print(json.dumps({"job": job, "data": result}, sort_keys=True, allow_nan=False),
                  file=samples, flush=True)
    write(root / "complete.json", {"sha256": sha(root / "samples.jsonl"),
                                   "spec": sha(root / "spec.json"), "count": len(jobs),
                                   "ended": datetime.now(timezone.utc).isoformat()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("hosts", "corpus", "out"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--group", choices=EXPERIMENTS, required=True)
    parser.add_argument("--tfm", required=True, choices=packages.TFMS)
    parser.add_argument("--selected", default="na")
    parser.add_argument("--number", required=True, type=int)
    parser.add_argument("--n", type=int, default=10)
    args = parser.parse_args()
    args.hosts, args.corpus, args.out = args.hosts.resolve(), args.corpus.resolve(), args.out.resolve()
    collect(args)
