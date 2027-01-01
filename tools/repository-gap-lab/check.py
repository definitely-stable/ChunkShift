"""Reconstruct the physical pins and exact GET spans from the fixed input definition."""

import hashlib
import json
from pathlib import Path
import struct
import sys
from copy import deepcopy
from functools import cache

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "repository-pack-lab"))
from v1_pack_verifier import crc32c

M = 1 << 20
LENGTH = M // 16
GAP = M - LENGTH
PRICE = [
    ("exact", 0, 16, 4, 0), ("threshold", GAP - 1, 16, 4, 0),
    ("zero", GAP, 0, 4, 0), ("bounded", GAP, 2, 4, 2),
    ("spare", GAP, 16, 4, 14), ("smaller", GAP, 16, 1, 0),
    ("bounded-repeat", GAP, 2, 4, 2),
]


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


@cache
def pin(p):
    header = struct.pack("<8sHHH2x32s16x", b"CSHPACK1", 1, 64, 2, bytes([p + 1]) * 32)
    digest = hashlib.sha256(header)
    directory = bytearray()
    index = []
    offset = 64
    for ordinal in range(31):
        length = GAP if ordinal % 2 else LENGTH
        body = bytes([p * 16 + ordinal // 2 + (128 if ordinal % 2 else 0)]) * length
        digest.update(body)
        directory.extend(struct.pack("<QIII4x", offset, length, length, crc32c(body)))
        index.append(hashlib.sha256(body).digest() + struct.pack("<I", ordinal))
        offset += length
    keys = b"".join(sorted(index))
    start = offset + len(directory)
    end = start + len(keys)
    footer = struct.pack("<8sIIQQQQQII", b"CSHPKFT1", 31, crc32c(header, directory, keys),
                         offset - 64, offset, len(directory), start, len(keys), 0, 0)
    tail = footer + struct.pack("<8sQIH2xQ", b"CSHPKTR1", end, 64, 1, end + 104)
    digest.update(directory + keys + tail + struct.pack("<I4x", crc32c(tail)))
    return digest.hexdigest()


def spans(saved):
    # At most four frames fit a request. Count the bought gaps from the
    # table. The smaller-cap control buys no gaps and uses singleton reads.
    result = []
    for p in range(2):
        i = 0
        while i < 16:
            extra = min(saved, 3, 15 - i)
            result.append([p, 64 + i * M, LENGTH + extra * M])
            saved -= extra
            i += extra + 1
    require(saved == 0, "span definition")
    return result


@cache
def output_pin():
    result = hashlib.sha256()
    for i in range(32):
        result.update(bytes([i]) * LENGTH)
    return result.hexdigest()


def verify(payload):
    require(set(payload) == {"runtime", "cpu", "pins", "trials"}, "unexpected fields")
    require(payload["runtime"].startswith(".NET 10.") and payload["cpu"] == "X64", "host")
    require(payload["pins"] == [pin(0), pin(1)], "physical pins")
    for row, (name, price, budget, cap, saved) in zip(payload["trials"], PRICE, strict=True):
        expected = spans(saved)
        size = 2 * M + saved * GAP
        peak = row["PeakConcurrency"]
        require(type(peak) is int and 1 <= peak <= 2, "admission")
        require(size == sum(entry[-1] for entry in expected) <= 16 * M, "window")
        require(size - 2 * M <= budget * M and max(r[2] for r in expected) <= cap * M, "budgets")
        target = dict(name=name, price=price, budget=budget * M, cap=cap * M, OutputBytes=2 * M,
                      UniqueFrames=32, Packs=2, Ranges=len(expected), TransferBytes=size,
                      VerifiedRepositoryBytes=2 * M, CandidateLocations=32, SelectedFrames=32,
                      ReorderBytes=2 * M, Retries=0, Requests=len(expected), PeakConcurrency=peak,
                      ReceivedBytes=size, sha256=output_pin(), spans=expected)
        require(json.dumps(row, sort_keys=True) == json.dumps(target, sort_keys=True), name)


def audit(path):
    require(path.stat().st_size <= 64 * 1024, "unexpected size")
    record = json.loads(path.read_bytes())
    verify(record)
    paths = [("pins", 0), ("trials", 5, "cap"), ("trials", 4, "price"), ("trials", 4, "budget"),
             ("trials", 0, "Requests"), ("trials", 0, "OutputBytes"), ("trials", 6, "sha256"),
             ("trials", 3, "spans", 0, 1), ("trials", 3, "spans", 1, 2),
             ("trials", 4, "VerifiedRepositoryBytes"), ("trials", 2, "TransferBytes")]
    for path in [*paths, None]:
        other = deepcopy(record)
        if path is None:
            other["trials"].reverse()
        else:
            obj = other
            for key in path[:-1]:
                obj = obj[key]
            key = path[-1]
            obj[key] = "changed" if isinstance(obj[key], str) else obj[key] + 1
        try:
            verify(other)
        except ValueError:
            continue
        raise AssertionError(path)
    print("7 trials, both physical pins, all ranges and logical bytes verified, 12 mutations rejected")


if __name__ == "__main__":
    audit(Path(sys.argv[1]))
