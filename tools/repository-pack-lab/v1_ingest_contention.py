"""REPO-INGEST-004. Short correctness and write-cost probe for independent writers."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import itertools
import json
import math
import os
from pathlib import Path
import tempfile

from v1_pack_verifier import Descriptor, verify
from v1_repository_process import ROW, _inspect_rows, _object, _read_ref
from v1_scale import launch, metadata, require

CELLS = list(itertools.product((1, 2, 4), (0, 50, 100)))
SOURCES = ("V1-INGEST.md", "Program.cs", "V1IngestContention.cs", "v1_ingest_contention.py", "v1_scale.py",
           "v1_repository_process.py", "v1_pack_verifier.py", "v1_segment_oracle.py",
           "../../src/ChunkShift.Repository/Catalogs/IngestPublication.cs",
           "../../src/ChunkShift.Repository/Catalogs/RepositoryStore.cs")


def keys(writers, overlap):
    # Independently enumerate the common prefix and private suffixes.
    shared = overlap * 8 // 100
    ids = list(range(shared)) + [8 * w + i for w in range(writers) for i in range(shared, 8)]
    return [sha256(bytes([i]) * 4096).digest() for i in ids]


def inspect(root, writers, overlap, prior=None):
    """Follow the ref, generation and root. Verify only the selected packs as members."""
    packs = 1 if overlap == 100 else writers
    sequence = packs + int(prior is not None)
    head = _read_ref(root, sequence)
    gen = _object(root / (head + ".gen"), b"CSREPG01", 160, int(sequence > 1), pin=head)
    parent = gen[32:64].hex() if sequence > 1 else None
    pin = gen[64:96].hex()
    if prior is not None:
        require((parent, pin) == prior, "Rebuild lineage or retained membership changed")
    body = _object(root / (pin + ".root"), b"CSROOT01", 64, tail=packs * ROW.size, pin=pin)
    rows = list(ROW.iter_unpack(body[64:]))
    _inspect_rows(root, rows, sequence, parent, head)
    actual = []
    for suite, flags, name, digest, size, count in rows:
        require((suite, flags) == (2, 0), "Unexpected suite or pack flags")
        with (root / (name.hex() + ".pack")).open("rb") as source:
            pack = verify(source, expected=Descriptor(suite, name, digest, size, count))
        for frame in pack.frames:
            require((frame.raw, frame.stored, frame.encoding) == (4096, 4096, 0), "Unexpected encoding")
            actual.append(frame.chunk_id)
    require(sorted(actual) == sorted(keys(writers, overlap)), "Missing, repeated or unexpected key")
    return head, pin


def audit(rows):
    require([(r["writers"], r["overlap"]) for r in rows] == CELLS, "Missing, reordered or repeated cell")
    for row in rows:
        n, overlap = row["writers"], row["overlap"]
        for key in ("writers", "overlap", "changes", "visible", "locations", "files", "copies", "installed",
                    "incoming", "retained", "stagedRefs", "rebases", "peak", "allocated"):
            require(type(row[key]) is int and row[key] >= 0, f"Bad count or size for {key}")
        for key in ("elapsedUs", "replayUs", "cpuUs"):
            require(math.isfinite(row[key]) and row[key] >= 0, f"Bad time for {key}")
        require(min(row[key] for key in ("elapsedUs", "replayUs", "peak", "allocated")) > 0, "Empty metric")
        expected = keys(n, overlap)
        visible = 1 if overlap == 100 else n
        require(row["changes"] == row["visible"] == visible, "Unexpected publication count")
        require(row["locations"] == len(expected), "Wrong location count")
        require(row["logicalSha256"] == sha256(b"".join(expected)).hexdigest(), "Identity mismatch")
        rebases = row["rebases"]
        require(n - 1 <= rebases <= n * (n - 1) // 2, "Unexplained rebase count")
        if overlap == 100:
            require(rebases == n - 1, "Identical losers should rebase once")
        require(n + (0 if overlap == 100 else rebases) <= row["stagedRefs"] <= n * 16,
                "Unexpected CAS staging count")
        partial = rebases if overlap == 50 else 0
        require(row["copies"] == 4 * partial and row["files"] == n + partial, "Unexpected rewrite count")
        require(row["incoming"] == n * (168 + 8 * 4156), "Original pack bytes")
        require(row["installed"] == row["incoming"] + partial * (168 + 4 * 4156), "Installed pack bytes")
        require(row["retained"] == visible * 168 + len(expected) * 4156, "Retained pack bytes")


def run(directory):
    directory.mkdir()
    record = metadata("REPO-INGEST-004", "001", [133, 10, 11], SOURCES)
    record["processorCountSetting"] = os.environ.get("DOTNET_PROCESSOR_COUNT")
    rows = []
    for n, overlap in CELLS:
        with tempfile.TemporaryDirectory(dir=directory) as work:
            root = Path(work) / "store"
            args = root, str(n), str(overlap)
            write = launch("repo-ingest-trial", "write", *args)
            prior = inspect(root, n, overlap)
            check = launch("repo-ingest-trial", "check", *args)
            inspect(root, n, overlap, prior)
            rows.append(dict(writers=n, overlap=overlap, **write, **check))
    audit(rows)
    record.update(rows=rows, finishedUtc=datetime.now(timezone.utc).isoformat())
    (directory / "results.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("run", "audit"))
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    if args.mode == "run":
        run(args.path.resolve())
    else:
        audit(json.loads(args.path.read_text(encoding="utf-8"))["rows"])
    print("Verified all nine REPO-INGEST-004 cells")
