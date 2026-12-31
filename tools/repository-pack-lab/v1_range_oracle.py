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
MIXED = {"clustered": (*range(8), *range(10, 14), 20, 21, 38, 61),
         "gapped": (0, 3, 6, 9, 10, 11, 12, 16, 19, 22, 25, 28, 33, 38, 45, 61)}


def _layout(goal):
    require(type(goal) is int and goal in first.GOALS["real"], "Unrecognized section target")
    return fit.reference()[1]["real", goal]


def _pack_rows(number):
    # The first 576 packs in run 001 have 977 raw eight-byte frames each.
    pack_id = sha256(f"scale-v1/ceiling/{number}".encode()).digest()
    items = [(struct.pack("<Q", 977 * number + n), None) for n in range(977)]
    pack = encode("raw", 2, pack_id, items)
    physical = bytes.fromhex(pack["packHex"])
    descriptor = struct.pack("<32s32sQI", pack_id, sha256(physical).digest(), len(physical), len(items))
    for f in pack["frames"]:
        location = struct.pack("<IQIIIH", f["ordinal"], f["offset"], 8, 8, int(f["crc32c"], 16), 0)
        yield bytes.fromhex(f["chunkId"]), descriptor + location


@cache
def _interior():
    # Recreate the first eight packs independently. Both mixed workloads
    # have equal verified bytes. Retain at most 63 candidate hits per slot.
    _, entries = _layout(1)
    selected = set().union(*CONTROLLED.values(), *MIXED.values())
    require(len({entries[i].size for i in selected}) == 1, "Different physical section sizes")
    rows = {i: [] for i in selected}
    starts = [e.first for e in entries]
    for number in range(8):
        for key, location in _pack_rows(number):
            i = bisect_right(starts, key) - 1
            if i in selected and len(rows[i]) < 63 and entries[i].first < key < entries[i].last:
                rows[i].append((key, location))
    require(all(len(hits) == 63 for hits in rows.values()), "Missing candidate keys")
    return rows


def _row(i, ordinal, absent):
    key, location = _interior()[i][ordinal]
    if not absent:
        return key, location
    # An interior miss must still trigger a full section check.
    key = key[:-1] + bytes([key[-1] ^ 1])
    entry = _layout(1)[1][i]
    require(entry.first < key < entry.last, "Miss left the target range")
    return key, None


@cache
def workload(goal, name):
    """Return sorted SHA-256 query bytes, number of hits and full answer witness."""
    _layout(goal)
    if name in ORIGINAL:
        return first.workload("real", ORIGINAL[name])
    require(goal == 1 and (name in CONTROLLED or name in MIXED), "Unknown workload or layout")
    if name in MIXED:
        rows = sorted(_row(i, n, (n + j) % 4 == 3)
                      for j, i in enumerate(MIXED[name]) for n in range(62 + (j < 8)))
        require(len(rows) == len({k for k, _ in rows}) == 1000, "Duplicate or missing mixed keys")
    else:
        rows = [_row(i, 0, i in (3, 6, 12)) for i in CONTROLLED[name]]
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
    if name in CONTROLLED or name in MIXED:
        require(slots == CONTROLLED.get(name, MIXED.get(name)), "Query shape changed")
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
