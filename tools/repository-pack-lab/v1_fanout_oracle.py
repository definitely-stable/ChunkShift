"""Independent query projections and first-byte fan-out for the ceiling fixture."""

from itertools import accumulate
from pathlib import Path
import struct

from v1_locations_oracle import _project
from v1_pack_verifier import verify
from v1_scale import PROFILES
from v1_threshold_oracle import _batch, _key


# Query count, first ordinal, exclusive end, first numbered file.
WINDOWS = ((32_000, 544, 736, 137), (48_000, 736, 976, 701))
FILTERS = {
    "head": lambda key: key[0] < 64,
    "middle": lambda key: 96 <= key[0] < 160,
    "high": lambda key: key[0] >= 192,
    "edges": lambda key: key[0] < 32 or key[0] >= 224,
    "eight": lambda key: 12 <= key[0] % 32 < 20,
    "stripes": lambda key: 3 <= key[0] % 8 < 5,
    "islands": lambda key: 96 <= key[1] < 160,
    "spread": lambda key: True,
}


def _queries(spans):
    """Choose keys in physical order within disjoint windows before sorting."""
    packs = len(spans)
    queries = {shape: {} for shape in FILTERS}
    for size, first, stop, origin in WINDOWS:
        order = [(origin + 405 * step) % packs for step in range(packs)]
        if len(set(order)) != packs or any(count < stop for _, count in spans):
            raise ValueError("Invalid ceiling window or file permutation")
        selected = {shape: [] for shape in FILTERS}
        for ordinal in range(first, stop):
            for p in order:
                key = _key(spans[p][0] + ordinal)
                for shape, accepts in FILTERS.items():
                    if len(selected[shape]) < size and accepts(key):
                        selected[shape].append(key)
            if all(len(keys) == size for keys in selected.values()):
                break
        for shape, keys in selected.items():
            if len(keys) != size:
                raise ValueError(f"{shape}/{size} insufficient keys in window")
            queries[shape][size] = _batch(keys, size)
    return queries


def _lookup(root, spans, queries):
    matches = {key: () for batches in queries.values() for keys in batches.values() for key in keys}
    counts = {}
    frequencies = [0] * 256
    for p, (start, count) in enumerate(spans):
        with (root / f"{p}.pack").open("rb") as source:
            pack = verify(source)
        d = pack.descriptor
        if d.suite != 2 or d.count != count or d.pack_id in counts:
            raise ValueError(f"ceiling/{p} unexpected pack geometry or identity")
        counts[d.pack_id] = count
        for frame in pack.frames:
            key = frame.chunk_id
            if frame.encoding or frame.raw != 8 or key != _key(start + frame.ordinal):
                raise ValueError(f"ceiling/{p}/{frame.ordinal} wrong fixture object")
            frequencies[key[0]] += 1
            if key in matches:
                if matches[key]:
                    raise ValueError("Unexpected additional location in ceiling")
                row = struct.pack("<IQIIIH", frame.ordinal, frame.offset, frame.raw,
                                  frame.stored, frame.crc, frame.encoding)
                matches[key] = ((d.pack_id, row),)
        del pack
    return counts, matches, frequencies


def expected(root: Path) -> tuple[dict[str, dict[str, dict]], list[int]]:
    """Verify all frames once. Retain locations only for actual query keys."""
    packs, total, _ = PROFILES["ceiling"]
    base, extra = divmod(total, packs)
    spans = [(p * base + min(p, extra), base + (p < extra)) for p in range(packs)]
    queries = _queries(spans)
    counts, matches, frequencies = _lookup(root, spans, queries)
    ids = sorted(counts)
    oracle = {}
    for shape, batches in queries.items():
        oracle[shape] = {}
        for size, keys in batches.items():
            answer = _project(keys, 2, matches, counts)
            if len(set(keys)) != size or answer["hits"] != size - size // 4:
                raise ValueError(f"{shape}/{size} unexpected distinct key or hit count")
            touched = {pid for key in keys for pid, _ in matches[key]}
            skipped = [i for i, pid in enumerate(ids) if pid not in touched]
            oracle[shape][str(size)] = dict(answer=answer, skipped=skipped)
    return oracle, list(accumulate(frequencies))
