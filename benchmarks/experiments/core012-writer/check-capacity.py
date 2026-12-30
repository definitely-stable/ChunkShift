#!/usr/bin/env python3
"""Check one runtime's A, B and C array snapshots and reused-block outcomes."""

import argparse
import json
from pathlib import Path


COUNTS = [0, 1, 64, 65, 4096, 4097, 8192, 8193]
FIELDS = ("ActiveArrays", "ActivePayloadBytes", "CumulativePayloadBytes", "ArraysAtLeast85000Bytes")


def expected(lane, count):
    if lane == "A":
        return (3, 294956, 294956, 2)
    if lane == "B":
        return (1, 147500, 147500, 1)
    if count == 0:
        return (0, 0, 0, 0)
    if count <= 64:
        return (1, 2348, 2348, 0)
    return (1, 147500, 149848, 1)


def read(directory, mode, runs, runtimes):
    path = directory / (mode + ".jsonl")
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    ids = {row["RunId"] for row in rows}
    if len(ids) != 1 or ids & runs:
        raise ValueError(f"{path} must have one distinct RunId")
    runs.update(ids)
    runtimes.update(row["Runtime"] for row in rows)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directories", type=Path, nargs=3, metavar="DIR", help="A, B and C in order")
    args = parser.parse_args()
    runs, runtimes, digests = set(), set(), set()
    for lane, directory in zip("ABC", args.directories):
        rows = read(directory, "inspect", runs, runtimes)
        if [row["Records"] for row in rows] != COUNTS:
            raise ValueError(f"{lane} occupancy sequence")
        for count, row in zip(COUNTS, rows):
            actual = tuple(row[field] for field in FIELDS)
            if actual != expected(lane, count):
                raise ValueError(f"{lane} at {count} records has unexpected array totals {actual}")

        layout, = read(directory, "layout", runs, runtimes)
        if layout["LayoutCases"] != 8192 or len(bytes.fromhex(layout["BlockBytesSha256"])) != 32:
            raise ValueError(f"{lane} incomplete layout checks")
        digests.add(layout["BlockBytesSha256"])

        summary = read(directory, "check", runs, runtimes)[-1]
        # A/B pilot logs predate the additional growth cases.
        expected_growth = 15 if lane == "C" or "GrowthSuspendedWrites" in summary else None
        if summary["SuspendedWrites"] != 6 or summary.get("GrowthSuspendedWrites") != expected_growth:
            raise ValueError(f"{lane} missing suspended writes")

    if len(runtimes) != 1 or len(digests) != 1:
        raise ValueError("Runs must use one runtime and produce identical CBLK layouts")
    print(json.dumps({"Runtime": runtimes.pop(), "BlockBytesSha256": digests.pop(),
                      "ArraySnapshots": 3 * len(COUNTS), "RunIds": sorted(runs)}))


if __name__ == "__main__":
    main()
