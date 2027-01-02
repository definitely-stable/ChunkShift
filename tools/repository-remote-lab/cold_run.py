"""REPO-REMOTE-007. One control followed by two independently bootstrapped readers."""
from collections import Counter
import contextlib
import ctypes
import json
import logging
import os
from pathlib import Path
import resource
import sys
import tempfile

import audit as control
import cold_audit as cold
from audit import LANES, require
from run import Parser, REPO, information, reap, stamp, worker


def exercise(provider, tools, revision):
    from providers import local_session
    lane = dict(started_utc=stamp(), passed=False, processes=0, readers={})
    handoff = []
    phase = "service"
    try:
        with local_session(provider, tools=tools) as session:
            for name in ("control", *cold.CAPS):
                phase = name
                trial = dict(started_utc=stamp(), passed=False, rows={}, grants=Counter())
                if name == "control":
                    lane["control"] = trial
                else:
                    lane["readers"][name] = trial

                with tempfile.TemporaryDirectory() as space:
                    work = Path(space) / "work"
                    work.mkdir()
                    mode = "--publish" if name == "control" else "--cold-" + name
                    lane["processes"] += 1
                    if not worker(work, mode, session, revision, trial, handoff=handoff):
                        return lane
                    phase = "audit"
                    if name == "control":
                        require(len(handoff) == 1)
                        control.audit(trial["rows"], trial["grants"])
                        control.files(work, trial["rows"])
                    else:
                        cold.audit(trial["rows"], trial["grants"], lane["control"]["rows"], cold.CAPS[name])
                        cold.files(work, trial["rows"])
                # Publisher, local cache and assembled files are gone before the next process starts.
                require(not Path(space).exists())
                trial.update(passed=True, finished_utc=stamp())
            phase = "cleanup"
            lane["isolated"] = True
        lane["passed"] = True
    except Exception:
        lane["failure"] = dict(phase=phase)
    finally:
        handoff.clear()
        lane["finished_utc"] = stamp()
    return lane


def main():
    parser = Parser(description=__doc__)
    parser.add_argument("--tools", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--sequence", type=int, required=True)
    args = parser.parse_args()
    require(1 <= args.sequence <= 999 and not args.output.exists() and
            not args.output.resolve().is_relative_to(REPO) and args.output.parent.is_dir())
    tools = args.tools.resolve(strict=True)
    with open(os.devnull, "w") as quiet, contextlib.redirect_stderr(quiet), contextlib.redirect_stdout(quiet):
        prior = cold.archived()
        record = information(tools, args.sequence, False)
        record["experiment_id"] = cold.EXPERIMENT
        record["run_id"] = record["run_id"].replace(control.EXPERIMENT, cold.EXPERIMENT, 1)
        record["workload"]["id"] = "local-cold-read-v1"
        record["control_sha256"] = cold.CONTROL_SHA
        require(record["providers_sha256"] == prior["providers_sha256"])
        require(ctypes.CDLL(None).prctl(36, 1, 0, 0, 0) == 0)
        record["lanes"] = {}
        for name in LANES:
            lane = exercise(name, tools, record["commit"])
            record["lanes"][name] = lane
            try:
                reap()
            except Exception:
                lane.update(passed=False, failure=dict(phase="cleanup"))
    record.update(finished_utc=stamp(), passed=all(v["passed"] for v in record["lanes"].values()))
    if record["passed"]:
        try:
            cold.decision(record)
        except Exception:
            record.update(passed=False, failure="comparison")
    text = json.dumps(record, indent=2, sort_keys=True, allow_nan=False)
    control.redacted(text)
    with args.output.open("x", encoding="utf-8") as destination:
        destination.write(text + "\n")
    for name, lane in record["lanes"].items():
        print(name, "passed" if lane["passed"] else "failed", lane.get("failure", {}).get("phase", ""))
    return 0 if record["passed"] else 1


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    try:
        status = main()
    except Exception:
        print("Cold trial setup failed", file=sys.stderr)
        status = 2
    sys.exit(status)
