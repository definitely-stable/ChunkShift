"""Reconstruct the physical requests for REPO-REMOTE-002 from retained frame lengths."""

import argparse
from itertools import accumulate
import json
import math
from pathlib import Path
import re

from audit_restore import require, table

MODES = (-2, -1, 0, 16, 64, 256, 1024)
CORPUS = "8b9c9d10d9d5d52eebd0903d390db7de76e066fe430f04d6cedc7b4d6412403f"
# Independent replay of seeded System.Random(148), including odd-frame repeats.
ORDERS = {
    "sparse": ([0, 5, 11, 15, 19, 25, 30, 0, 15, 31],
               "705bf6957dbc82796bbc149dad9f45b28e3f19278f5cf4931d1c5c268ebb06a8"),
    "mixed": ([0, 1, 2, 3, 7, 9, 10, 11, 15, 16, 17, 18, 19, 25, 28, 29, 30, 31, 9, 1, 19, 30, 2],
              "c003c6d7590e9326f684bd153074a6b0feb7fce45f0f147a49b1702cbe3318ad"),
}
SCHEMA = ("work sample position mode phase slices unique logical packs ranges gets connections peak retries "
          "payload authenticated proof cached proof_ms setup_ms first_ms total_ms cpu_ms allocated sha256")


def plan(order, lengths, mode):
    count = payload = 0
    block = max(mode * 1024, 1)
    for begin, end in ([(0, 16), (16, 32)] if mode == -2 else [(0, 32)]):
        offsets = list(accumulate(lengths[begin:end], initial=64))
        physical = offsets[-1] + 60 * (end - begin) + 104
        tail = None
        for key in sorted(set(order)):
            if not begin <= key < end:
                continue
            start = offsets[key - begin] // block * block
            stop = min(physical, (offsets[key - begin + 1] + block - 1) // block * block)
            if tail is None or start - tail > 8192:
                count += 1
                payload += stop - start
            else:
                payload += stop - tail
            tail = stop
    cache = 0 if mode <= 0 else (physical + block - 1) // block * 32
    return count, payload, cache


def expected_rows(lengths):
    for name, (order, digest) in ORDERS.items():
        total = sum(98304 - (i * 43) % 79 - 17 * i for i in order)
        for sample in range(7):
            for position in range(7):
                mode = MODES[(sample + position) % 7]
                ranges, payload, cached = plan(order, lengths, mode)
                for phase in ("first", "repeat"):
                    proof = cached if phase == "first" else 0
                    yield dict(work=name, sample=sample + 1, position=position + 1, mode=mode, phase=phase,
                               slices=len(order), unique=len(set(order)), logical=total, packs=2 if mode == -2 else 1,
                               ranges=ranges, gets=ranges + int(proof > 0), retries=0, payload=payload,
                               authenticated=payload if mode > 0 else 0, proof=proof, cached=cached, sha256=digest)


def audit(directory: Path):
    runs = json.loads((directory / "manifest.json").read_text())["runs"]
    require([run["tfm"] for run in runs] == ["net10.0", "net11.0"], "remote runtime coverage")
    for run in runs:
        details = dict(line.split(" ", 1) for line in run["details"])
        lengths = [int(value) for value in details["stored"].split(",")]
        physical, full_digest = details["full"].split()
        require(run["corpus"] == CORPUS and len(lengths) == 32 and
                all(n == 98304 if i % 2 == 0 else 0 < n < 98304 for i, n in enumerate(lengths)) and
                int(physical) == 168 + sum(lengths) + 60 * 32, "frame layout")
        identities = [full_digest, *details["halves"].split(), *(details[f"root{k}"] for k in MODES[3:])]
        require(len(set(identities)) == len(identities) == 7 and
                all(re.fullmatch("[0-9a-f]{64}", digest) for digest in identities), "identities")
        rows = table(directory / run["tfm"] / "ranges.tsv", SCHEMA)
        for row, expected in zip(rows, expected_rows(lengths), strict=True):
            for field, value in expected.items():
                require(row[field] == str(value), (run["tfm"], expected, field, row[field]))
            require(1 <= int(row["peak"]) <= 2 and int(row["phase"] == "first") <= int(row["connections"]) <= 2,
                    "session limits")
            proof, setup, first, total, cpu = (float(row[f"{f}_ms"]) for f in ("proof", "setup", "first", "total", "cpu"))
            require(0 <= proof <= setup <= first <= total < math.inf and 0 < cpu < math.inf and
                    (proof > 0) == (expected["proof"] > 0) and int(row["allocated"]) > 0, "time or allocation")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    audit(parser.parse_args().directory)
    print("Validated both runtimes and 392 HTTP request plans.")
