"""Match a separate Linux strace control pass to every lane by handle and direction."""

import json
from pathlib import Path
import re
import sys
from collections import Counter


def complete_lines(path):
    pending = {}
    for line in path.read_text().splitlines():
        # -f -o writes the TID at the left. A call may resume after an intervening thread ran.
        pid, sep, body = line.partition(" ")
        if not (sep and pid.isdigit()):
            raise ValueError(f"missing TID: {line[:80]}")
        body = body.lstrip()
        if body.endswith("<unfinished ...>"):
            if pid in pending:
                raise ValueError(f"nested call for {pid}")
            pending[pid] = body.removesuffix("<unfinished ...>").rstrip()
            continue
        if body.startswith("<... "):
            body = pending.pop(pid) + body.split(" resumed>", 1)[1]
        yield body
    if pending:
        raise ValueError("unfinished calls")


def report(control, trace):
    control = json.loads(control.read_text(encoding="utf-8-sig"))
    if control["Command"] != "trace":
        raise ValueError("need a distinct trace run")
    lanes = {}
    for case in control["Cases"]:
        for lane in case["Lanes"]:
            name = lane["Name"]
            lanes[name] = {
                "api": lane["Calls"],
                "expected": case["Transfer" if name.startswith("read.") else "Output"],
                "observed": 0,
                "syscalls": Counter(),
            }
    for line in complete_lines(trace):
        call = re.match(r"(\w+)\(\d+<[^>]+/((read|write)\.[\w-]+)\.e1>", line)
        if not call:
            continue
        op, name, direction = call.groups()
        # Exclude creation of the lane-specific input and readback of staging files.
        if direction not in op:
            continue
        result = re.search(r"=\s+(-?\d+)\s*$", line)
        if not result or int(result[1]) <= 0:
            raise ValueError(f"unexpected system call result: {line[-120:]}")
        lane = lanes[name]
        lane["observed"] += int(result[1])
        lane["syscalls"][op] += 1
    for name, lane in lanes.items():
        if lane["observed"] != lane["expected"]:
            raise ValueError(f"missing or surplus data transfer: {name} {lane}")
    return {"pack": control["Pack"], "lanes": lanes}


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: python syscalls.py trace.json syscalls.log")
    print(json.dumps(report(Path(sys.argv[1]), Path(sys.argv[2])), indent=2))
