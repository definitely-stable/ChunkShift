"""Independent workloads and byte-range forecasts for the pinned real E2 layouts."""

from bisect import bisect_right
from functools import cache
from hashlib import sha256
from itertools import accumulate, groupby
import struct

import v1_first as first
import v1_first_fit as fit
from v1_scale import require
from v1_vectors import encode

ORIGINAL = {"point": "1", "eight": "8", "dense": "1000"}
CONTROLLED = {"adjacent": tuple(range(8)), "scattered": tuple(range(0, 16, 2)),
              "alternating": (0, 2, 4, 6)}


def _layout(goal):
    require(type(goal) is int and goal in first.GOALS["real"], "Unrecognized section target")
    return fit.reference()[1]["real", goal]


@cache
def _controlled():
    # Recreate pack 0 independently. All selected slots have an interior
    # hit in it. The two 8-key cases overlap at slots 0, 2, 4, 6.
    _, entries = _layout(1)
    pack_id = sha256(b"scale-v1/ceiling/0").digest()
    items = [(struct.pack("<Q", n), None) for n in range(977)]
    pack = encode("raw", 2, pack_id, items)
    physical = bytes.fromhex(pack["packHex"])
    descriptor = struct.pack("<32s32sQI", pack_id, sha256(physical).digest(), len(physical), len(items))
    selected = set().union(*CONTROLLED.values())
    require(len({entries[i].size for i in selected}) == 1, "Different physical section sizes")
    rows = {}
    for i in selected:
        e = entries[i]
        for frame in pack["frames"]:
            key = bytes.fromhex(frame["chunkId"])
            if e.first < key < e.last:
                if i in (3, 6, 12):
                    # An interior miss must still trigger a full section check.
                    key = key[:-1] + bytes([key[-1] ^ 1])
                    require(e.first < key < e.last, "Miss left the target range")
                    rows[i] = key, None
                else:
                    location = struct.pack("<IQIIIH", frame["ordinal"], frame["offset"],
                                           len(bytes.fromhex(frame["rawHex"])), len(bytes.fromhex(frame["storedHex"])),
                                           int(frame["crc32c"], 16), frame["encoding"])
                    rows[i] = key, descriptor + location
                break
    require(rows.keys() == selected, "Missing a selected slot in pack 0")
    return rows


def workload(goal, name):
    """Return sorted SHA-256 query bytes, number of hits and full answer witness."""
    _layout(goal)
    if name in ORIGINAL:
        return first.workload("real", ORIGINAL[name])
    require(goal == 1 and name in CONTROLLED, "Unknown workload or layout")
    rows = [_controlled()[i] for i in CONTROLLED[name]]
    hits = sum(v is not None for _, v in rows)
    require(4 * hits == 3 * len(rows), "Changed hit ratio")
    witness = b"".join(k + (b"\x00" if v is None else b"\x01" + v) for k, v in rows)
    return b"".join(k for k, _ in rows), hits, sha256(witness).hexdigest()


def touched(goal, name):
    """Resolve the actual query keys against inclusive GIC ranges without reading a GIX."""
    _, entries = _layout(goal)
    keys = first.query_keys(workload(goal, name)[0])
    require(keys == sorted(set(keys)), "Expected distinct sorted keys")
    slots = tuple(i for i, e in enumerate(entries) if any(e.first <= k <= e.last for k in keys))
    if name in CONTROLLED:
        require(slots == CONTROLLED[name], "Query shape changed")
    return slots


def ranges(goal, slots, max_bytes, max_sections):
    """Cover sorted cache misses by maximal adjacent spans within both hard bounds."""
    inv, entries = _layout(goal)
    require(type(max_bytes) is int and max_bytes > 0 and type(max_sections) is int and max_sections > 0,
            "Expected positive integral budgets")
    offsets = tuple(accumulate((e.size for e in entries), initial=64 + inv["catalogBytes"]))
    require(offsets[-1] == 64 + inv["total"], "Unexpected E2 extent")
    chosen = []
    for i in slots:
        require(type(i) is int and 0 <= i < len(entries) and (not chosen or i > chosen[-1]),
                "Expected strictly increasing valid slot numbers")
        require(entries[i].size <= max_bytes, "Section exceeds the byte limit")
        chosen.append(i)

    # A constant difference between slot number and rank defines an
    # uninterrupted run. Search its prefix sums for the last legal end.
    result = []
    for _, run in groupby(enumerate(chosen), key=lambda pair: pair[1] - pair[0]):
        indices = [i for _, i in run]
        start, end = indices[0], indices[-1] + 1
        while start < end:
            limit = min(start + max_sections, end)
            stop = bisect_right(offsets, offsets[start] + max_bytes, start + 1, limit + 1) - 1
            require(stop > start, "Invalid zero-length range")
            result.append(dict(first=start, count=stop - start, offset=offsets[start],
                               bytes=offsets[stop] - offsets[start]))
            start = stop
    return result
