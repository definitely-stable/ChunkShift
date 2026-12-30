"""Preserve, verify and re-evaluate complete comparison jobs without executing their contents."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

import evaluate
from hosts import require, sha
import matched
import records

FILES = ("spec.json", "samples.jsonl", "complete.json", "summary.json")


def fingerprint(data):
    return sha256(data).hexdigest()


def inspect(files, repeat=False):
    spec = json.loads(files["spec.json"])
    seal = json.loads(files["complete.json"])
    require(seal["spec"] == fingerprint(files["spec.json"]) and
            seal["sha256"] == fingerprint(files["samples.jsonl"]), "recorded SHA-256 mismatch")
    rows = [json.loads(row) for row in files["samples.jsonl"].splitlines()]
    summary = json.loads(files["summary.json"])
    if "group" in spec:
        ids = spec["runs"]
        require(seal["count"] == len(rows) == spec["count"], "missing observations")
        if repeat:
            require(evaluate.evaluate(spec, rows) == summary, "different comparison results")
    elif spec.get("matched"):
        ids = [spec["run"]]
        require(seal["count"] == len(rows) == sum(1 for _ in matched.schedule(spec["pilot"])),
                "incomplete matched writer experiment")
        if repeat:
            require(matched.analyze(spec, rows) == summary, "different matched writer results")
    else:
        ids = [spec["run"]]
        require(len(rows) == sum(1 for _ in records.schedule(spec["lanes"], spec["n"])),
                "incomplete ready-record experiment")
        if repeat:
            require(list(records.analyze(spec, rows)) == summary, "different writer results")
    require(ids and len(set(ids)) == len(ids), "missing or duplicate run identifier")
    return dict(runs=ids, commit=spec["commit"], tfm=spec["tfm"], count=len(rows),
                start=spec["started"], end=seal["ended"],
                sha256={k: fingerprint(v) for k, v in files.items()})


def member(name, data, archive):
    # No local mtimes or machine-specific paths in the ZIP directory.
    item = ZipInfo(name)
    item.compress_type = ZIP_DEFLATED
    archive.writestr(item, data)


def valid_name(name):
    require(re.fullmatch(r"[a-z0-9][a-z0-9.-]*", name), "invalid job name")


def store(path, jobs):
    index = {}
    blobs = {}
    for job in sorted(jobs):
        valid_name(job.name)
        require(job.name not in index, "duplicate job")
        files = {f: (job / f).read_bytes() for f in FILES}
        index[job.name] = inspect(files)
        blobs[job.name] = files
    with ZipFile(path, "x") as archive:
        member("index.json", (json.dumps(index, indent=2, sort_keys=True) + "\n").encode(), archive)
        for job, files in blobs.items():
            for f, data in files.items():
                member(f"{job}/{f}", data, archive)


def verify(path, repeat):
    with ZipFile(path, "r") as archive:
        index = json.loads(archive.read("index.json"))
        names = {"index.json"} | {f"{job}/{f}" for job in index for f in FILES}
        require(index and len(archive.namelist()) == len(names) and set(archive.namelist()) == names,
                "unexpected files")
        seen = set()
        for job, expected in index.items():
            valid_name(job)
            files = {f: archive.read(f"{job}/{f}") for f in FILES}
            actual = inspect(files, repeat=repeat)
            require(actual == expected and seen.isdisjoint(actual["runs"]), "index or RunId mismatch")
            seen.update(actual["runs"])
            print(job, actual["count"], *actual["runs"])
    print(sha(path), path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--collect", type=Path, nargs="+", help="create a fresh ZIP from completed job directories")
    parser.add_argument("--repeat", action="store_true", help="recompute all summaries with the current evaluator")
    args = parser.parse_args()
    if args.collect:
        store(args.archive, args.collect)
    verify(args.archive, args.repeat)
