"""Capture on clean Linux x64 and replay deterministic graph evidence."""

import argparse
from datetime import datetime, timezone
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import platform
import re
import resource
import subprocess
import sys
import time

import checker
from checker import require


ID = "REPO-VERIFY-001"
BASE = Path(__file__).resolve().parent
VERSION = "explicit-bfs-v3"
CONTRACT = "d7e707bb3d5eafeef4c721856b4fdc51bd8bb63f"
FILES = ("machine.py", "oracle.py", "checker.py", "run.py", "test_checker.py", "README.md")


def canonical(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")).encode("ascii")


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def definition():
    sources = {name: digest(BASE / name) for name in FILES}
    profile = {"checker": VERSION, "contractSnapshot": CONTRACT, "sourcesSha256": sources,
               "stateFuse": checker.MAX_STATES, "depthFuse": checker.MAX_DEPTH}
    return {**profile, "definitionSha256": sha256(canonical(profile)).hexdigest()}


def git(*args):
    return subprocess.check_output(["git", *args], cwd=BASE, text=True).strip()


def identity(utc, sequence, commit):
    require(re.fullmatch(r"[0-9a-f]{40}", commit) and re.fullmatch(r"[0-9]{3}", sequence),
            "invalid capture identity")
    date = datetime.fromisoformat(utc).astimezone(timezone.utc)
    return f"{ID}/RUN-{date:%Y%m%d}-{sequence}-{commit[:7]}-linux-x64"


def origin(sequence):
    require((platform.system(), platform.machine()) == ("Linux", "x86_64"), "capture needs Linux x64")
    require(os.environ.get("PYTHONHASHSEED") == "0", "capture needs PYTHONHASHSEED=0")
    require(not git("status", "--porcelain", "--untracked-files=normal"), "dirty worktree")
    start = datetime.now(timezone.utc).isoformat()
    commit = git("rev-parse", "HEAD")
    cpu = Path("/proc/cpuinfo").read_text().split("model name", 1)[1].splitlines()[0].split(":")[1]
    return {
        "experimentId": ID, "issues": [11, 139, 147],
        "runId": identity(start, sequence, commit), "startedUtc": start, "sequence": sequence,
        "commit": commit, "dirty": False, "definition": definition(),
        "host": {"os": platform.platform(), "distribution": platform.freedesktop_os_release()["PRETTY_NAME"],
                 "cpu": cpu.strip(), "affinity": sorted(os.sched_getaffinity(0))},
        "runtime": {"python": sys.version, "implementation": sys.implementation.name,
                    "executableSha256": digest(Path(sys.executable)), "hashSeed": 0,
                    "argv": sys.orig_argv},
        "input": "Six complete baseline graphs and 64 single-fault searches through first failure",
        "sampleCount": 1, "graphs": {}, "passed": False,
    }


def capture(sequence, target):
    record = origin(sequence)
    with target.open("x", encoding="utf-8") as stream:
        wall, cpu = time.perf_counter_ns(), time.process_time_ns()
        try:
            checker.campaign(record["graphs"])
            record["passed"] = True
        except Exception as error:
            record["failure"] = repr(error)
            raise
        finally:
            record["metrics"] = {
                "campaignWallNs": time.perf_counter_ns() - wall,
                "campaignCpuNs": time.process_time_ns() - cpu,
                "processPeakRssKiB": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            }
            json.dump(record, stream, indent=2, sort_keys=True, allow_nan=False)
            stream.write("\n")
    print(record["runId"], record["metrics"])


def verify(record):
    require(record["experimentId"] == ID and record["passed"] is True and record["dirty"] is False,
            "invalid capture")
    require(record["runId"] == identity(record["startedUtc"], record["sequence"], record["commit"]),
            "unexpected RunId")
    require(canonical(record["definition"]) == canonical(definition()), "source or protocol changed")
    graphs = {}
    checker.campaign(graphs)
    require(canonical(graphs) == canonical(record["graphs"]), "graph or witness mismatch")
    print(record["runId"], "replayed every graph and witness")


def main():
    for limit, ceiling in ((resource.RLIMIT_AS, 384 << 20), (resource.RLIMIT_CPU, 48)):
        lower, upper = resource.getrlimit(limit)
        cap = min(bound for bound in (lower, upper, ceiling) if bound != resource.RLIM_INFINITY)
        resource.setrlimit(limit, (cap, cap))
    cli = argparse.ArgumentParser(description=__doc__)
    modes = cli.add_subparsers(dest="action", required=True)
    save = modes.add_parser("capture")
    save.add_argument("sequence", help="three digit run number for this UTC date")
    save.add_argument("target", type=Path)
    modes.add_parser("verify").add_argument("target", type=Path)
    args = cli.parse_args()
    if args.action == "capture":
        capture(args.sequence, args.target)
    else:
        verify(json.loads(args.target.read_text(encoding="utf-8")))


if __name__ == "__main__":
    main()
