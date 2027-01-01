"""Authenticate a private E2 image against an independently admitted catalog.

This checks the binding of the embedded GIC and every section. Admission of
the retained pack set remains a separate v1_segment_oracle.compare check.
"""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import struct

import v1_segment_oracle as oracle
from v1_segment_oracle import _require


HEADER = struct.Struct("<8sHHIQQ32s")
LIMITS = oracle.Limits(catalog_bytes=96 + 112 * 4096, segments=4096, segment_bytes=64 << 20,
                       descriptors=262_144, total_bytes=128 << 20)
PACK = oracle.PackLimits(decoded=1 << 30)


def _take(stream, count):
    block = stream.read(count)
    _require(len(block) == count, "Truncated E2 object")
    return block


def _geometry(stream, entry):
    # Check every byte while retaining only endpoints and one small read buffer.
    header = _take(stream, 64)
    expected = struct.pack("<8sHHH2xIII36x", b"CSGIDX01", 1, 64, entry.suite,
                           entry.keys, entry.copies, entry.packs)
    _require(header == expected, "Section header or counts")
    digest = sha256(header)

    def consume(count):
        while count:
            block = _take(stream, min(count, 128 << 10))
            digest.update(block)
            count -= len(block)

    first = _take(stream, 32)
    digest.update(first)
    last = first
    if entry.keys > 1:
        consume(32 * (entry.keys - 2))
        last = _take(stream, 32)
        digest.update(last)
    _require((first, last) == (entry.first, entry.last), "Section range")
    consume(entry.size - 96 - 32 * entry.keys)
    _require(_take(stream, 32) == entry.digest == digest.digest(), "Section digest or pin")


def _full(stream, entry):
    data = _take(stream, entry.size)
    oracle.check_segment(data, entry, LIMITS, PACK)
    if entry.copies >= 1024:
        start = 64 + 32 * entry.keys
        owners = memoryview(data)[start:start + 4 * entry.copies]
        previous, copies = -1, 1
        for parent, in struct.iter_unpack("<I", owners):
            copies = copies + 1 if parent == previous else 2
            _require(copies <= 1024, "Too many copies")
            previous = parent


def verify(path: Path, expected_catalog: str, *, full=True):
    """Check all pins and exact geometry. Full mode also parses every GIX row."""
    with path.open("rb") as stream:
        size = stream.seek(0, 2)
        _require(HEADER.size <= size <= LIMITS.total_bytes, "E2 byte budget")
        stream.seek(0)
        header = _take(stream, HEADER.size)
        pin = sha256(header).hexdigest()
        _require(path.name == pin + ".e2", "E2 header pin")
        magic, version, length, flags, n, total, catalog = HEADER.unpack(header)
        _require((magic, version, length, flags) == (b"CSGE2D01", 1, 64, 0), "E2 header")
        _require(catalog.hex() == expected_catalog, "Untrusted E2 catalog")
        _require(total == size and 208 <= n <= min(size - HEADER.size, LIMITS.catalog_bytes)
                 and (n - 96) % 112 == 0, "E2 directory length")
        _, entries = oracle.read_catalog(_take(stream, n), catalog, LIMITS)
        _require(entries and all(e.level == 1 and e.suite == entries[0].suite for e in entries),
                 "Expected one homogeneous L1 directory")
        _require(HEADER.size + n + sum(e.size for e in entries) == total, "E2 section extents")
        for entry in entries:
            rows = entry.keys + entry.copies
            _require(rows <= entry.keys * min(entry.packs, 1024) and rows <= entry.packs * PACK.count,
                     "Section multiplicity")
            (_full if full else _geometry)(stream, entry)
        _require(stream.tell() == total and not stream.read(1) and stream.seek(0, 2) == total, "Unstable E2 file")
    return dict(pin=pin, catalog=expected_catalog, sections=len(entries), directoryBytes=HEADER.size + n,
                bytes=total, rows=sum(e.keys + e.copies for e in entries))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("expected_catalog", help="Trusted lowercase GIC digest")
    parser.add_argument("--geometry-only", action="store_true", help="Verify pins and geometry, omit row validation")
    args = parser.parse_args()
    try:
        print(json.dumps(verify(args.path, args.expected_catalog, full=not args.geometry_only)))
    except (OSError, ValueError) as error:
        parser.exit(1, f"{type(error).__name__}: {error}\n")
