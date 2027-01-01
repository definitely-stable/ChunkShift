"""Independent direct-A publication series check. Follow only the given genesis and accepted pins."""

from dataclasses import replace
from hashlib import file_digest, sha256
from pathlib import Path
import struct

from test_v1_segment_oracle import segment
from v1_pack_verifier import Descriptor, verify
from v1_repository_process import ROW, _exact, _object, _read_ref, _row
from v1_scale import require
from v1_segment_oracle import Limits, _read, check_segment, read_catalog
from v1_segments import is_hash

LIMITS = Limits(segments=512, catalog_bytes=64 << 10, segment_bytes=64 << 20, descriptors=8192)
DECODE_ROWS = 65_536


def _pack(directory, row, decode):
    suite, flags, identity, digest, size, count = row
    require((suite, flags) == (2, 0) and 1 <= count <= 65_536 and
            168 + 60 * count <= size <= 256 << 20, "Pack descriptor")
    with (directory / (identity.hex() + ".pack")).open("rb") as stream:
        require(stream.seek(0, 2) == size, "Pack length")
        stream.seek(0)
        if decode:
            return verify(stream, expected=Descriptor(suite, identity, digest, size, count))
        require(stream.read(64) == struct.pack("<8sHHH2x32s16x", b"CSHPACK1", 1, 64, suite, identity),
                "Seed pack header")
        stream.seek(-104, 2)
        require(stream.read(12) == struct.pack("<8sI", b"CSHPKFT1", count), "Seed frame count")
        stream.seek(0)
        require(file_digest(stream, "sha256").digest() == digest, "Seed pack changed")


def _large_segment(folder, e, rows):
    # Recheck the supplied stable pin in full without materializing millions of Python Frame objects.
    image = memoryview(_exact(folder / (e.digest.hex() + ".gix"), e.size))
    require(image[-32:] == e.digest == sha256(image[:-32]).digest(), "Seed segment digest")
    require(image[:64] == struct.pack("<8sHHH2xIII36x", b"CSGIDX01", 1, 64, 2, e.keys, e.copies, e.packs)
            and image[64:96] == e.first and image[32 + 32 * e.keys:64 + 32 * e.keys] == e.last, "Seed GIX bounds")
    prior = b""
    for row in struct.iter_unpack("<32s32sQI", image[-32 - 76 * e.packs:-32]):
        require(prior < row[0] and rows.get(row[0]) == (2, 0, *row), "Seed PackTable")
        prior = row[0]


def _coverage(folder, entry, verified):
    source = {identity: (p, bytearray(p.descriptor.count)) for identity, p in verified.items()}
    check_segment(_exact(folder / (entry.digest.hex() + ".gix"), entry.size), entry, LIMITS, source=source)
    # Pack insertion order is append-only. A growing projection never renumbers an older frame.
    return int.from_bytes(b"".join(mask for _, mask in source.values()), "little")


def _metrics(previous, entries, locations):
    old = {e.digest for e in previous}
    stable = {e.digest for e in previous if e.level}
    l0 = sum(e.level == 0 for e in entries)
    return dict(l0=l0, stable=len(entries) - l0, locations=locations,
                activeGixBytes=sum(e.size for e in entries),
                addedGixBytes=sum(e.size for e in entries if e.digest not in old),
                stableBytesChanged=sum(e.size for e in entries if e.level and e.digest not in stable))


def verify_series(directory: Path, seed: dict, additions: list, samples: list) -> list[dict]:
    """Check all generations, final named ref and each intermediate compaction before the overlay."""
    require(len(additions) == len(samples) <= 128 and sum(len(p["frames"]) for p in additions) <= 4096,
            "Series budget")
    count, locations = seed["packs"], seed["locations"]
    require(0 < count <= 8192 - len(additions) and count <= locations <= LIMITS.total_rows and
            is_hash(seed["space"]), "Seed dimensions")
    space = seed["space"]
    folder = directory / ("idx-" + space)
    large = locations > DECODE_ROWS
    rows, verified, coverage = {}, {}, {}
    seed_stable = ()
    previous, catalog_pin, generation = (), None, bytes(32)
    metrics = []

    def read(pin):
        data = _read(folder / (pin.hex() + ".gic"), LIMITS.catalog_bytes)
        return read_catalog(data, pin, LIMITS)

    def validate(entries):
        nonlocal coverage
        require(sum(e.keys + e.copies for e in entries) == locations and
                all(e.suite == 2 for e in entries), "Index dimensions")
        if large:
            require(tuple(e for e in entries if e.level) == seed_stable, "Unexpected large stable change")
        active, covered = {}, 0
        for e in entries:
            if large and e.level:
                continue
            active[e] = coverage[e] if e in coverage else _coverage(folder, e, verified)
            covered |= active[e]
        # All rows must match verified pack frames. Equal cardinality and a full union also rule out
        # duplicated ordinals or an omitted location hidden behind the same logical key in another pack.
        require(covered.bit_count() == locations - (seed["locations"] if large else 0), "Physical coverage")
        coverage = active

    for step, sample in enumerate([seed, *samples]):
        require((not step or sample["sequence"] == step + 1) and
                all(is_hash(sample[k]) for k in ("generation", "root", "catalog")), "Generation pins")
        pin = sample["generation"]
        gen = _object(directory / (pin + ".gen"), b"CSREPG01", 160, int(step > 0), pin=pin)
        require(gen[16:64] == struct.pack("<Q8x32s", step + 1, generation) and
                gen[64:] == bytes.fromhex(sample["root"] + sample["catalog"] + space), "Generation lineage")
        root = sample["root"]
        body = _object(directory / (root + ".root"), b"CSROOT01", 64, tail=80 * (count + step), pin=root)
        require(body[16:64] == struct.pack("<I44x", count + step), "Root shape")
        current_pin = bytes.fromhex(sample["catalog"])
        parent, entries = read(current_pin)
        if not step:
            for row in ROW.iter_unpack(body[64:]):
                require(row[2] not in rows, "Duplicate seed PackId")
                rows[row[2]] = row
            require(sum(r[5] for r in rows.values()) == locations, "Seed frame count")
            for identity, row in rows.items():
                pack = _pack(directory, row, not large)
                if not large:
                    verified[identity] = pack
            require(parent is None and all(e.level for e in entries), "Expected stable genesis")
            if large:
                seed_stable = entries
                for e in entries:
                    _large_segment(folder, e, rows)
        else:
            basis = previous
            if parent != catalog_pin:
                require(parent is not None, "Missing compaction pin")
                grandparent, basis = read(parent)
                require(grandparent == catalog_pin, "Compaction ancestry")
                validate(basis)
            addition = additions[step - 1]
            row = _row(addition)
            require(row[2] not in rows, "Repeated addition")
            rows[row[2]] = row
            verified[row[2]] = _pack(directory, row, True)
            locations += row[5]
            delta, _ = segment(2, [addition])
            require(entries == (replace(delta, level=0), *basis), "Unexpected delta overlay")
            metrics.append(_metrics(previous, entries, locations))
        require(list(ROW.iter_unpack(body[64:])) == sorted(rows.values()), "Root membership")
        validate(entries)
        previous, catalog_pin, generation = entries, current_pin, bytes.fromhex(pin)
    require(_read_ref(directory, len(samples) + 1) == generation.hex(), "Final ref")
    return metrics
