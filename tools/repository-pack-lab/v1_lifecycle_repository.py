"""REPO-PUBLISH-004. Independent output and physical-coverage checks for repo-lifecycle.

Rerun on a private worker directory before discarding it. Require exact agreement
for every logical byte, retained address and named generation. No throughput gate.
The independent decoder has its own one-million-physical-location ceiling.
"""

import argparse
from hashlib import file_digest, sha256
import json
from pathlib import Path
import struct

from v1_repository_process import _inspect_rows
from v1_scale import require


def audit(directory: Path, result: dict, unique: int, lookups: int) -> dict:
    require(2 <= unique <= 1_000_000 and unique <= lookups <= 100_000_000 and lookups % unique == 0,
            "Unsupported independent workload extent")
    block = min(50_000, unique // 2)
    repeats = lookups // unique
    require((result["unique"], result["lookups"], result["repeats"]) == (unique, lookups, repeats),
            "Wrong occurrence count")
    rows = []
    output = sha256()
    with (directory / "restored.bin").open("rb") as restored:
        for index, first in enumerate(range(0, unique, block)):
            count = min(unique - first, block)
            identity = sha256(f"scale-v1/lifecycle-{unique}/{index}".encode("ascii")).digest()
            path = directory / (identity.hex() + ".pack")
            size = 168 + 68 * count
            require(path.stat().st_size == size, "Unexpected Fixed24 extent")
            with path.open("rb") as pack:
                digest = file_digest(pack, "sha256").digest()
            rows.append((2, 0, identity, digest, size, count))
            source = struct.pack(f"<{count}Q", *range(first, first + count))
            for _ in range(repeats):
                require(restored.read(len(source)) == source, "Restored bytes differ")
                output.update(source)
        require(not restored.read(1), "Trailing bytes")

    require(result["sha256"] == output.hexdigest() and result["restoredBytes"] == lookups * 8,
            "Output witness mismatch")
    require(result["packCount"] == len(rows) and result["packBytes"] == sum(row[4] for row in rows),
            "Pack totals")
    phases = result["phases"]
    require([p["phase"] for p in phases] == ["create", "publish", "append", "read", "compact",
                                             "recover", "scrub", "restore", "compare"], "Lifecycle phases")
    require([p["sequence"] for p in phases] == [None, 1, 2, 2, 3, 4, 4, 4, 4], "Lifecycle sequence")
    state, _, entries = _inspect_rows(directory, rows, 4, phases[4]["generation"])
    require(all(p["root"] == state["root"] and p["locations"] == unique for p in phases[2:]),
            "Lost root membership")
    require(all(p["generation"] == state["generation"] and p["catalog"] == state["catalog"] for p in phases[5:]),
            "Rebuilt pins differ")
    return dict(sha256=output.hexdigest(), verifiedOccurrences=lookups, verifiedLocations=unique,
                segments=len(entries), root=state["root"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("result", type=Path)
    parser.add_argument("unique", type=int)
    parser.add_argument("lookups", type=int)
    args = parser.parse_args()
    print(json.dumps(audit(args.directory, json.loads(args.result.read_text()), args.unique, args.lookups)))
