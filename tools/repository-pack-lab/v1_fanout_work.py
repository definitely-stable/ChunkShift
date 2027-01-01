"""Replay sequential cursor advances for the retained fanout workload."""

import argparse
from array import array
from bisect import bisect_left
from itertools import accumulate
import json
from pathlib import Path

from v1_fanout import audit
from v1_fanout_oracle import _queries
from v1_scale import PROFILES, require
from v1_threshold_oracle import _key


def ranks(requested, source):
    """Stream source IDs into lower-bound ranks only for requested keys."""
    counts = array("I", [0]) * (len(requested) + 1)
    hits = bytearray(len(requested))
    histogram = [0] * 256
    for key in source:
        histogram[key[0]] += 1
        i = bisect_left(requested, key)
        if i < len(requested) and requested[i] == key:
            require(not hits[i], "expected distinct source keys")
            hits[i] = 1
            i += 1
        counts[i] += 1
    return array("I", accumulate(counts)), hits, list(accumulate(histogram))


def advances(batch, requested, positions, hits, ends):
    """Count sequential row advances, including hits, excluding search probes."""
    cursor = limit = gap32 = lower = fanout = long_gaps = matches = 0
    prefix = -1
    for key in batch:
        index = bisect_left(requested, key)
        require(requested[index] == key, "missing rank")
        pos, hit = positions[index], hits[index]
        require(pos >= cursor, "non-monotone rank")
        gap = pos - cursor
        gap32 += min(gap, 32) + hit
        long_gaps += gap > 32
        if prefix == -1:
            lower = -pos
        if key[0] != prefix:
            prefix = key[0]
            limit = ends[prefix - 1] if prefix else 0
        cursor = pos + hit
        matches += hit
        fanout += cursor - limit
        limit = cursor
    return matches, gap32, lower + cursor, fanout, long_gaps


def replay(data):
    audit(data)
    packs, n, _ = PROFILES["ceiling"]
    base, extra = divmod(n, packs)
    batches = _queries([(p * base + min(p, extra), base + (p < extra)) for p in range(packs)])
    requested = sorted({key for cases in batches.values() for keys in cases.values() for key in keys})
    positions, hits, ends = ranks(requested, (_key(i) for i in range(n)))
    original = data["profiles"]["ceiling"]
    require(ends == original["ends"], "source histogram mismatch")
    for shape, cases in batches.items():
        for q, keys in cases.items():
            matched, *counts = advances(keys, requested, positions, hits, ends)
            require(matched == original["oracle"][shape][str(q)]["answer"]["hits"], "hit count mismatch")
            yield shape, q, *counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    print("shape Q Gap32 LowerBound Fanout8 gaps_over_32")
    for row in replay(json.loads((args.directory / "results.json").read_text())):
        print(*row)
