"""Verify an L1 refinement of an admitted pinned generation and predict first-read GIX I/O.

The source is an explicit trusted input, not a discovery mechanism for retained packs.
Use v1_segment_oracle.compare separately for admission against the pack set.
"""

from bisect import bisect_left
from pathlib import Path
import struct
from typing import Iterable

import v1_segment_oracle as oracle


LIMITS = oracle.Limits(segment_bytes=64 << 20, descriptors=262_144,
                       total_rows=1_500_000_000, total_bytes=128 << 30)


def _catalog(path, limits):
    oracle._require(path.suffix == ".gic" and len(path.stem) == 64
                    and all(c in "0123456789abcdef" for c in path.stem), "Pinned catalog name")
    data = oracle._read(path, limits.catalog_bytes)
    parent, entries = oracle.read_catalog(data, bytes.fromhex(path.stem), limits)
    oracle._require(all(e.level == 1 for e in entries), "Expected only stable L1")
    return parent, entries, len(data)


def predict(catalog: Path, suite: int, queries: Iterable[bytes], limits=LIMITS):
    """Count inclusive ranges touched, even for misses inside a range. Read only the GIC."""
    _, entries, _ = _catalog(catalog, limits)
    return predict_entries(entries, suite, queries)


def predict_entries(entries, suite, queries):
    oracle._require(type(suite) is int and suite in (1, 2), "Unknown suite")
    ranges = [e for e in entries if e.suite == suite]
    ends = [e.last for e in ranges]
    opens = size = lo = 0
    previous = None
    for key in queries:
        oracle._require(type(key) is bytes and len(key) == 32
                        and (previous is None or key > previous), "Expected sorted unique 32-byte keys")
        previous = key
        i = bisect_left(ends, key, lo)
        if i < len(ranges) and ranges[i].first <= key:
            opens += 1
            size += ranges[i].size
            lo = i + 1
    return dict(opens=opens, bytes=size, catalogBytes=96 + 112 * len(entries))


def _image(path, entry, limits, pack_limits):
    file = path.with_name(entry.digest.hex() + ".gix")
    data = oracle._read(file, limits.segment_bytes, entry.size)
    oracle.check_segment(data, entry, limits, pack_limits)
    return memoryview(data)


def _owners(image, entry, start, count):
    offset = 64 + 32 * entry.keys + 4 * start
    return struct.iter_unpack("<I", image[offset:offset + 4 * count])


def _columns(image, entry, first, extra, part):
    # A complete key slice is two spans in each location column, primaries then copies.
    offset = 64 + 32 * entry.keys + 4 * entry.copies
    for width in (4, 4, 8, 4, 4, 4, 2):
        primary = offset + first * width
        alternate = offset + (entry.keys + extra) * width
        yield image[primary:primary + part.keys * width], image[alternate:alternate + part.copies * width]
        offset += width * (entry.keys + entry.copies)


def _descriptors(image, entry, spans):
    table = image[-32 - 76 * entry.packs:-32]
    for span in spans:
        for (ordinal,) in struct.iter_unpack("<I", span):
            yield table[76 * ordinal:76 * (ordinal + 1)]


def _check_slice(source, entry, first, extra, child, part, limits, pack_limits):
    image = _image(child, part, limits, pack_limits)
    start = 64 + 32 * first
    oracle._require(source[start:start + 32 * part.keys] == image[64:64 + 32 * part.keys], "Key mismatch")
    for (old,), (new,) in zip(_owners(source, entry, extra, part.copies),
                              _owners(image, part, 0, part.copies), strict=True):
        oracle._require(old == first + new, "Alternate parent mismatch")

    before = _columns(source, entry, first, extra, part)
    after = _columns(image, part, 0, 0, part)
    # Segment-local ordinals may change. Resolve them to complete 76-byte descriptors.
    for old, new in zip(_descriptors(source, entry, next(before)),
                        _descriptors(image, part, next(after)), strict=True):
        oracle._require(old == new, "Pack descriptor mismatch")
    for old, new in zip(before, after, strict=True):
        oracle._require(old == new, "Frame mismatch")


def _check_source(path, entry, child, parts, limits, pack_limits):
    source = _image(path, entry, limits, pack_limits)
    first = extra = 0
    while first < entry.keys:
        part = next(parts, None)
        oracle._require(part is not None and part.suite == entry.suite
                        and first + part.keys <= entry.keys and extra + part.copies <= entry.copies,
                        "Missing or crossing child range")
        _check_slice(source, entry, first, extra, child, part, limits, pack_limits)
        first += part.keys
        extra += part.copies
    oracle._require(extra == entry.copies, "Missing alternate locations")


def compare(source: Path, child: Path, limits=LIMITS, pack_limits=oracle.PackLimits()):
    """Authenticate and compare one source and one child image at a time, in catalog order."""
    _, entries, _ = _catalog(source, limits)
    parent, children, catalog_bytes = _catalog(child, limits)
    oracle._require(parent == bytes.fromhex(source.stem), "Parent pin mismatch")
    parts = iter(children)
    for entry in entries:
        _check_source(source, entry, child, parts, limits, pack_limits)
    oracle._require(next(parts, None) is None, "Trailing child range")
    keys, copies = sum(e.keys for e in children), sum(e.copies for e in children)
    return dict(source=source.stem, catalog=child.stem, sourceSegments=len(entries), segments=len(children),
                keys=keys, copies=copies, rows=keys + copies, packRows=sum(e.packs for e in children),
                bytes=sum(e.size for e in children), catalogBytes=catalog_bytes)
