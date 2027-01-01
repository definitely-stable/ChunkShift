"""Portable second check of the deterministic E1 workload and measurement contract."""

from hashlib import sha256
import json
from pathlib import Path
import struct
import sys


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def check(path):
    report = json.loads(path.read_text(encoding="utf-8-sig"))
    command = report["Command"]
    require(command in {"check", "sample", "trace"}, "unknown command")
    require(report["Experiment"] == "REPO-REMOTE-001" and report["Frames"] == 55, "workload")
    require(report["Pack"] == "e8134c8ae3d16d2777c2f0e8e62802e6edc810f660285089652b9618ff83f980", "pack")
    require(len(set(report["Controls"])) == (38 if command == "check" else 0), "controls")
    require(report["Rounds"] == (21 if command == "sample" else 1), "round count")
    require([case["Name"] for case in report["Cases"]] == ["dense", "gapped", "islands"], "cases")

    # Independent byte oracle. Physical position in the counter stream determines every byte.
    payload = struct.pack("<105472I", *range(1, 105473))
    order = [5, 12, 19, 2, 9, 16, 23, 6, 13, 20, 9, 16, 3, 10, 17, 0, 7, 14, 21, 4, 11, 18, 1, 8, 15, 22]
    for case in report["Cases"]:
        name = case["Name"]
        offsets = [i * 8192 + (0 if name == "dense" else 196608 + i // 3 * 4096) for i in order]
        output = b"".join(payload[start:start + 8192] for start in offsets)[137:-89]
        require(case["OutputHash"] == sha256(output).hexdigest() and case["Output"] == len(output), name)
        spans = {"dense": [(64, 196608)], "gapped": [(196672, 225280)],
                 "islands": [(196672 + i * 28672, 24576) for i in range(8)]}[name]
        require([(r["Offset"], r["Length"]) for r in case["Ranges"]] == spans, name)
        require(case["Transfer"] == sum(n for _, n in spans) == case["Gap"] + 196608, name)
        require(len(set(lane["Name"] for lane in case["Lanes"])) == (18 if name == "islands" else 16), name)
        for lane in case["Lanes"]:
            require(1 <= lane["MaxInFlight"] <= lane["Depth"], lane["Name"])
            if command == "sample":
                rows = lane["Sample"]["Rows"]
                require(len(rows) == 21 and all(len(row) == len(report["Columns"]) for row in rows), lane["Name"])
            else:
                require(lane["Sample"] is None, lane["Name"])
    print(f"{path}: verified 3 plans and 50 lanes")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("usage: python verify.py check.json [sample.json] [trace.json]")
    for arg in sys.argv[1:]:
        check(Path(arg))
