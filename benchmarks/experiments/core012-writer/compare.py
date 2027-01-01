#!/usr/bin/env python3
"""Compare emitted CSM files and verify their actual records with the independent decoder."""

import argparse
import hashlib
import importlib.util
import json
import struct
from pathlib import Path


DECODER = Path(__file__).resolve().parents[3] / "tools/csm-fixtures/decode.py"
spec = importlib.util.spec_from_file_location("csm_decoder", DECODER)
decoder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(decoder)
COUNTS = (0, 1, 56, 57, 63, 64, 65, 3640, 3641, 4095, 4096, 4097, 4159, 4160, 4161, 8191, 8192, 8193)
SUITES = {"sha256": decoder.SHA256_SUITE, "blake3": decoder.BLAKE3_SUITE}
PAIRS = [
    (struct.pack("<I", i + 1) + bytes((37 * i + 71 * j + 17) & 255 for j in range(4, 32)),
     0x01020304 + 7919 * i)
    for i in range(8193)
]


def require(condition, message):
    if not condition:
        raise ValueError(message)


class CheckRecords:
    """Check each decoded pair in order without accumulating a million entries."""

    def __init__(self):
        self.count = 0
        self.length = 0

    def append(self, pair):
        if pair != PAIRS[self.count % len(PAIRS)]:
            raise ValueError(f"Unexpected encoded pair at {self.count}")
        self.count += 1
        self.length += pair[1]


def read_lane(directory, expected, million):
    rows = [json.loads(line) for line in directory.with_suffix(".jsonl").read_text().splitlines()]
    require(len({row["RunId"] for row in rows}) == 1, f"Missing or mixed RunId in {directory}")
    require(len({row["Runtime"] for row in rows}) == 1, f"Mixed runtime in {directory}")
    if not million:
        summary = rows.pop()
        require(summary["SuspendedWrites"] == 6 and summary["ZeroLengthRejected"]
                and summary["RepeatedCompleteRejected"] and summary["CallerOwnsOutput"],
                f"Expected writer state checks in {directory}")
    files = {row["File"]: row for row in rows}
    require(len(files) == len(rows) and set(files) == expected, f"Incomplete log for {directory}")
    require({file.name for file in directory.glob("*.csm")} == expected,
            f"Missing or extra output in {directory}")
    return files


def verify_case(file, count, suite, bidx, lanes):
    reference = next(reversed(lanes))
    data = (reference / file).read_bytes()
    for directory in lanes:
        if directory != reference:
            require((directory / file).read_bytes() == data, f"Byte mismatch in {directory / file}")

    records = CheckRecords()
    verdict = decoder.decode(data, records)
    require(verdict["outcome"] == "valid", f"Decoder rejected {file} {verdict}")
    require(verdict["hashSuite"] == suite and verdict["hasBidx"] == bidx
            and verdict["profileId"] == "fastcdc.gear.chunkshift.v1.64k"
            and verdict["chunkCount"] == records.count == count
            and verdict["contentLength"] == records.length
            and verdict["cblkCount"] == (count + 4095) // 4096,
            f"Unexpected metadata in {file}")

    expected = {
        "File": file, "Count": count, "Suite": suite, "Bidx": bidx,
        "ContentLength": records.length, "ChunkBlockCount": verdict["cblkCount"],
        "PhysicalLength": len(data), "ManifestId": verdict["computedManifestId"],
        "FileDigest": verdict["fileDigest"], "Sha256": hashlib.sha256(data).hexdigest().upper(),
    }
    for directory, rows in lanes.items():
        row = rows[file]
        require(all(row[key] == value for key, value in expected.items()),
                f"Reported results disagree with {directory / file}")

    print(json.dumps(expected), flush=True)
    return expected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--million", action="store_true", help="compare the one-million-pair runs")
    parser.add_argument("directories", type=Path, nargs="+", help="output directories with adjacent .jsonl logs")
    args = parser.parse_args()
    counts = (1_000_000,) if args.million else COUNTS
    expected = {f"{name}-{count}-{bit}.csm"
                for name in SUITES for count in counts for bit in (0, 1)}
    lanes = {directory: read_lane(directory, expected, args.million) for directory in args.directories}
    runs = [next(iter(files.values()))["RunId"] for files in lanes.values()]
    require(len(runs) == len(set(runs)) == len(args.directories) >= 2, "Pass distinct writer runs")

    for name, suite in SUITES.items():
        for count in counts:
            a, b = [verify_case(f"{name}-{count}-{bit}.csm", count, suite, bool(bit), lanes)
                    for bit in (0, 1)]
            require(a["ManifestId"] == b["ManifestId"] and a["FileDigest"] != b["FileDigest"],
                    "BIDX should change physical identity only")
    print(json.dumps({"RunIds": runs, "Decoded": len(expected), "ComparedFiles": len(lanes) * len(expected)}))


if __name__ == "__main__":
    main()
