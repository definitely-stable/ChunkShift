"""Verify stable A and E2 lifecycle outputs against explicit, independently decoded packs."""

from contextlib import nullcontext
from hashlib import sha256
from pathlib import Path
import re

from v1_pack_verifier import RebuildLimits, rebuild
from v1_section_oracle import HEADER, LIMITS, PACK, _take
from v1_segment_oracle import _read, _require, check_segment, read_catalog


def _digest(value):
    _require(isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value), "Expected lowercase digest")
    return bytes.fromhex(value)


def _directory(stream, pin, expected):
    size = stream.seek(0, 2)
    _require(HEADER.size <= size <= LIMITS.total_bytes, "E2 byte budget")
    stream.seek(0)
    header = _take(stream, HEADER.size)
    _require(sha256(header).hexdigest() == pin, "E2 header pin")
    magic, version, length, flags, n, total, catalog = HEADER.unpack(header)
    _require((magic, version, length, flags) == (b"CSGE2D01", 1, HEADER.size, 0), "E2 header")
    _require(catalog == expected and total == size, "E2 catalog or length")
    _require(208 <= n <= min(size - HEADER.size, LIMITS.catalog_bytes) and (n - 96) % 112 == 0,
             "E2 directory length")
    return _take(stream, n), size


def check(directory: Path, catalog: str, pin: str, paths: list[Path], parent: str | None = None):
    """Compare one homogeneous L1 output. The digest covers GIC then GIXs in slot order.

    The small lab fixtures share the E2 ceilings and the Python pack decoder's
    aggregate limits. Keep one GIX at a time alongside the decoded frame map.
    """
    expected = _digest(catalog)
    predecessor = None if parent is None else _digest(parent)
    if pin != "split":
        _digest(pin)
    with nullcontext() if pin == "split" else (directory / (pin + ".e2")).open("rb") as stream:
        if stream is None:
            gic = _read(directory / (catalog + ".gic"), LIMITS.catalog_bytes)
            size = None
        else:
            gic, size = _directory(stream, pin, expected)
        actual, entries = read_catalog(gic, expected, LIMITS)
        _require(actual == predecessor, "Unexpected catalog parent")
        _require(entries and all(e.level == 1 and e.suite == entries[0].suite for e in entries),
                 "Expected one homogeneous L1 directory")
        total = len(gic) + sum(e.size for e in entries)
        _require(total + HEADER.size <= LIMITS.total_bytes, "Layout exceeds paired byte budget")
        if size is not None:
            _require(total + HEADER.size == size, "E2 section extents")
        locations = sum(e.keys + e.copies for e in entries)
        _require(locations <= RebuildLimits().locations, "Lifecycle row budget")
        source = {v.descriptor.pack_id: (v, bytearray(v.descriptor.count)) for v in rebuild(paths, PACK)}
        _require(locations == sum(len(coverage) for _, coverage in source.values()), "Retained row count")
        digest = sha256(gic)
        for entry in entries:
            if stream is None:
                data = _read(directory / (entry.digest.hex() + ".gix"), LIMITS.segment_bytes, entry.size)
            else:
                data = _take(stream, entry.size)
            check_segment(data, entry, LIMITS, PACK, source=source)
            digest.update(data)
            del data
        _require(all(all(coverage) for _, coverage in source.values()), "Missing retained physical location")
        if stream is not None:
            _require(stream.tell() == size and not stream.read(1) and stream.seek(0, 2) == size, "Unstable E2 file")
    return dict(catalog=catalog, pin=pin, parent=parent, sections=len(entries), locations=locations,
                packs=len(source), extras=sum(e.copies for e in entries), bytes=size or total,
                sha256=digest.hexdigest(), segments=[[e.digest.hex(), e.size] for e in entries])
