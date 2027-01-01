"""Independent #145 validation of a pinned candidate catalog and its exact Pack v1 map."""

import argparse
from dataclasses import dataclass, fields
from hashlib import sha256
import json
from pathlib import Path
import struct
from typing import Iterable

from v1_pack_verifier import Descriptor, Frame, Limits as PackLimits, RebuildLimits, rebuild


class InvalidIndex(ValueError):
    """The catalog, a segment, or their relation to the supplied packs is invalid."""


def _require(ok, reason):
    if not ok:
        raise InvalidIndex(reason)


@dataclass(frozen=True)
class Limits:
    # Private oracle policy, independent of the wire widths.
    catalog_bytes: int = 8 << 20
    segments: int = 65_536
    segment_bytes: int = 128 << 20
    locations: int = 1_000_000
    descriptors: int = 65_536
    total_bytes: int = 512 << 20
    total_rows: int = 4_000_000

    def __post_init__(self):
        for field in fields(self):
            value = getattr(self, field.name)
            if type(value) is not int or value < 0:
                raise ValueError(f"{field.name} must be a nonnegative integer")


@dataclass(frozen=True, slots=True)
class Entry:
    level: int
    suite: int
    keys: int
    copies: int
    packs: int
    first: bytes
    last: bytes
    digest: bytes

    @property
    def size(self):
        return 96 + 62 * self.keys + 34 * self.copies + 76 * self.packs

    def validate(self, limits):
        _require(self.suite in (1, 2), "Unknown suite")
        _require(0 < self.keys and 0 <= self.copies and 0 < self.packs <= self.keys + self.copies,
                 "Segment counts")
        _require(self.first == self.last if self.keys == 1 else self.first < self.last, "Key range")
        _require(self.keys + self.copies <= limits.locations and self.packs <= limits.descriptors
                 and self.size <= limits.segment_bytes, "Segment budget")


def _read(path, maximum, exact=None):
    with path.open("rb") as stream:
        n = stream.seek(0, 2)
        _require(96 <= n <= maximum and (exact is None or n == exact), "File length")
        stream.seek(0)
        data = stream.read(n)
        _require(len(data) == n and not stream.read(1), "Source length changed")
    return data


def _authenticate(data, pin):
    _require(data[-32:] == pin == sha256(memoryview(data)[:-32]).digest(), "Digest or pin")


def read_catalog(data: bytes, pin: bytes, limits: Limits = Limits()):
    """Validate all metadata and aggregate bounds before opening any referenced segment."""
    _require(96 <= len(data) <= limits.catalog_bytes, "Catalog size")
    magic, version, header, flags, zero, count, reserved, parent = struct.unpack_from("<8sHHHHI12s32s", data)
    _require((magic, version, header, zero, reserved) == (b"CSIGEN01", 1, 64, 0, bytes(12)), "Catalog header")
    _require(flags == 1 or (flags == 0 and parent == bytes(32)), "Parent reference")
    _require(count <= limits.segments and len(data) == 96 + 112 * count, "Catalog geometry")
    _authenticate(data, pin)
    entries, seen = [], set()
    rows = size = 0
    for fields_ in struct.iter_unpack("<HHIII32s32s32s", memoryview(data)[64:-32]):
        entry = Entry(*fields_)
        entry.validate(limits)
        rows += entry.keys + entry.copies
        size += entry.size
        _require(rows <= limits.total_rows and size <= limits.total_bytes, "Aggregate index budget")
        _require(entry.digest not in seen, "Duplicate segment")
        seen.add(entry.digest)
        if entries:
            prev = entries[-1]
            _require(prev.level <= entry.level, "Level order")
            if entry.level and entry.level == prev.level:
                _require((prev.suite, prev.last) < (entry.suite, entry.first), "Stable range order")
        entries.append(entry)
    return (parent if flags else None), tuple(entries)


def check_segment(data: bytes, ref: Entry, limits: Limits = Limits(),
                  pack_limits: PackLimits = PackLimits(), *, source=None):
    """Validate a whole SoA image. Optionally compare every row to independently verified packs."""
    ref.validate(limits)
    _require(len(data) == ref.size, "Segment size")
    magic, version, header, suite, flags, n, c, p, unused = struct.unpack_from("<8sHHHHIII36s", data)
    _require((magic, version, header, flags, unused) == (b"CSGIDX01", 1, 64, 0, bytes(36)), "Segment header")
    _require((suite, n, c, p) == (ref.suite, ref.keys, ref.copies, ref.packs), "Catalog descriptor")
    _authenticate(data, ref.digest)
    keys = memoryview(data)[64:64 + 32 * n]
    _require(keys[:32] == ref.first and keys[-32:] == ref.last, "Catalog range")
    cursor = 64 + len(keys)
    parents = struct.iter_unpack("<I", memoryview(data)[cursor:cursor + 4 * c])
    cursor += 4 * c
    columns = []
    for fmt in "IIQIIIH":
        item = struct.Struct("<" + fmt)
        columns.append((item, cursor))
        cursor += item.size * (n + c)

    def coordinates(row):
        return tuple(fmt.unpack_from(data, start + row * fmt.size)[0] for fmt, start in columns)

    table = []
    for identity, digest, size, count in struct.iter_unpack("<32s32sQI", memoryview(data)[cursor:-32]):
        _require(not table or identity > table[-1].pack_id, "PackId order")
        payload = size - 168 - 60 * count
        _require(1 <= count <= pack_limits.count and count * 60 <= pack_limits.index
                 and size <= pack_limits.physical and 0 <= payload <= count * min(pack_limits.stored, 0xffffffff),
                 "Pack geometry")
        table.append(Descriptor(suite, identity, digest, size, count))
    _require(len(table) == p, "Pack count")

    # Walk primary keys and their sparse copies together. Validate the inverse
    # ordering separately, without allocating from the sum of descriptor counts.
    physical = []
    parent = next(parents, None)
    extra = n
    last = b""
    for i, (key,) in enumerate(struct.iter_unpack("<32s", keys)):
        _require(last < key, "Key order")
        last = key
        row, last_pack, length = i, -1, None
        while True:
            pack, ordinal, offset, raw, stored, crc, encoding = coordinates(row)
            _require(last_pack < pack < p, "Pack ordinal or alternate order")
            _require(length is None or length == raw, "Conflicting logical lengths")
            last_pack, length = pack, raw
            desc = table[pack]
            _require(ordinal < desc.count and raw <= pack_limits.raw and stored <= pack_limits.stored,
                     "Frame ordinal or length")
            _require((encoding == 0 and raw == stored) or (encoding == 1 and stored > 0), "Encoding")
            end = desc.physical - 104 - 60 * desc.count
            _require(64 <= offset <= end - stored, "Payload bounds")
            _require(ordinal != 0 or offset == 64, "First extent")
            remaining = desc.count - ordinal - 1
            _require(end - offset - stored <= remaining * min(pack_limits.stored, 0xffffffff), "Last extent")
            if source is not None:
                _require(desc.pack_id in source, "Foreign pack")
                verified, covered = source[desc.pack_id]
                _require(verified.descriptor == desc, "Pack descriptor mismatch")
                _require(verified.frames[ordinal] == Frame(ordinal, key, offset, raw, stored, crc, encoding),
                         "Physical location mismatch")
                covered[ordinal] = 1
            physical.append(((pack << 32) | ordinal) * (n + c) + row)
            if parent != (i,):
                break
            row, extra = extra, extra + 1
            parent = next(parents, None)
    _require(parent is None and extra == n + c, "Invalid or unsorted alternate parent")
    physical.sort()
    prev_pack, prev_ord, prev_end, decoded = -1, -1, 64, 0
    for tag in physical:
        pack, ordinal, offset, raw, stored, _, _ = coordinates(tag % (n + c))
        if pack != prev_pack:
            _require(pack == prev_pack + 1, "Unused pack")
            prev_ord, prev_end, decoded = -1, 64, 0
        decoded += raw
        _require(decoded <= pack_limits.decoded, "Decoded byte budget")
        gap = ordinal - prev_ord - 1
        _require(gap >= 0 and 0 <= offset - prev_end <= gap * min(pack_limits.stored, 0xffffffff), "Physical order or coverage")
        prev_pack, prev_ord, prev_end = pack, ordinal, offset + stored
    _require(prev_pack == p - 1, "Unused final pack")


def compare(catalog: Path, paths: Iterable[Path], limits: Limits = Limits(),
            pack_limits: PackLimits = PackLimits(),
            total: RebuildLimits = RebuildLimits(packs=1024, physical=16 << 30, index=128 << 20,
                                                locations=1_000_000, decoded=32 << 30)):
    """Caller supplies an immutable catalog path and exact retained pack set. Never infer membership."""
    _require(catalog.suffix == ".gic" and len(catalog.stem) == 64
             and all(c in "0123456789abcdef" for c in catalog.stem), "Pinned catalog name")
    pin = bytes.fromhex(catalog.stem)
    _, entries = read_catalog(_read(catalog, limits.catalog_bytes), pin, limits)
    # The Pack v1 decoder checks every payload, descriptor, identity and logical length.
    source = {v.descriptor.pack_id: (v, bytearray(v.descriptor.count))
              for v in rebuild(paths, pack_limits, total)}
    for entry in entries:
        path = catalog.with_name(entry.digest.hex() + ".gix")
        check_segment(_read(path, limits.segment_bytes, entry.size), entry, limits, pack_limits, source=source)
    _require(all(all(coverage) for _, coverage in source.values()), "Missing retained physical location")
    return dict(catalogSha256=catalog.stem, segments=len(entries), packs=len(source),
                locations=sum(len(coverage) for _, coverage in source.values()),
                rows=sum(e.keys + e.copies for e in entries))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalog", type=Path)
    parser.add_argument("packs", type=Path, nargs="*")
    args = parser.parse_args()
    try:
        print(json.dumps(compare(args.catalog, args.packs)))
    except (OSError, ValueError) as error:
        parser.exit(1, f"{type(error).__name__}: {error}\n")
