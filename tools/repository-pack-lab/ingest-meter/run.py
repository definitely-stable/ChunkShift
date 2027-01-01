"""Launch each measured cell once. Preserve all responses and partial results."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys

from build import HERE, LAB, ROOT
from check import ORDER, audit, check_row, require


def store(path, result):
    path.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def command(*args):
    return subprocess.check_output(args, cwd=ROOT, text=True).strip()


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def main(out, run):
    revision = command("git", "rev-parse", "HEAD")
    require(not command("git", "status", "--porcelain") and len(os.sched_getaffinity(0)) == 1, "source or CPU")
    require(re.fullmatch(r"REPO-INGEST-005/RUN-[0-9]{8}-[0-9]{3}-" +
                         revision[:7] + r"-linux-x64", run), "run identity")
    cells = out / "cells"
    dest = out / "results.json"
    require(not dest.exists(), "used output")
    cells.mkdir()
    sources = (out / "timed/sources.json").read_bytes()
    require(sources == (out / "plain/sources.json").read_bytes(), "unmatched builds")
    for item, digest in json.loads(sources).items():
        require(sha256((ROOT / item).read_bytes()).hexdigest() == digest, f"source drift {item}")
    report = dict(run=run, revision=revision, timestamp=timestamp(), cells=[], binaries={},
                  cpu=sorted(os.sched_getaffinity(0)), sources=sha256(sources).hexdigest(),
                  runtime=[line.split(" [")[0] for line in command("dotnet", "--list-runtimes").splitlines()
                           if line.startswith("Microsoft.NETCore.App 10.")],
                  os=platform.system(), machine=platform.machine(), sdk=command("dotnet", "--version"),
                  protocol=sha256((HERE / "README.md").read_bytes()).hexdigest())
    workers = {}
    for build in ("plain", "timed"):
        directory = out / build / LAB / "bin/Release/net10.0"
        workers[build] = directory / "ChunkShift.Repository.PackLab.dll"
        report["binaries"][build] = {p.stem: sha256(p.read_bytes()).hexdigest()
                                     for p in directory.glob("ChunkShift*.dll")}
    store(dest, report)
    for i, (name, code, unique) in enumerate(ORDER):
        path = cells / str(i)
        path.mkdir()
        record = dict(ordinal=i, build=name, started=timestamp(), exit=None)
        report["cells"].append(record)
        store(dest, report)
        proc = subprocess.run(["dotnet", workers[name], path, str(code), str(unique)], cwd=out,
                              capture_output=True, timeout=90,
                              env={**os.environ, "DOTNET_PROCESSOR_COUNT": "1", "DOTNET_GCHeapHardLimit": "20000000"})
        record["exit"] = proc.returncode
        record["ended"] = timestamp()
        (path / "stdout").write_bytes(proc.stdout)
        (path / "stderr").write_bytes(proc.stderr)
        store(dest, report)
        proc.check_returncode()
        record.update(json.loads(proc.stdout))
        store(dest, report)
        check_row(record, i)
        print(i, name, code, unique, record["wallNs"], record["cpuNs"], record["Peak"], flush=True)
    audit(report)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: run.py BUILD_ROOT RUN_ID")
    main(Path(sys.argv[1]).resolve(), sys.argv[2])
