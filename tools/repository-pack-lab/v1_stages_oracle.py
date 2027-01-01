"""Independent query results and per-pack hit counts for the stage fixtures."""

from collections import Counter
from hashlib import sha256
from pathlib import Path
import struct

from v1_cache_oracle import _lookup as mixed_lookup
from v1_fanout_oracle import WINDOWS, _lookup, _queries as prior_queries
from v1_locations_oracle import _project
from v1_scale import PROFILES
from v1_threshold_oracle import _batch, _key


PACKS = (64, 128, 256, 512, 1024)
MIXED = {32_000: (128, 96, 80), 48_000: (128, 112)}


def _queries(spans):
    # Rotate through ordinals present in every file. At full width neither
    # case wraps, yielding the same candidates as run 004's spread trace.
    cycle = min(count for _, count in spans)
    queries = {}
    for size, first, _, origin in WINDOWS:
        queries[size] = {}
        for width in PACKS:
            order = [(origin + 405 * step) % len(spans) for step in range(width)]
            if len(set(order)) != width or size > cycle * width:
                raise ValueError("Insufficient distinct locations in the requested files")
            keys = [_key(spans[order[i % width]][0] + (first + i // width) % cycle)
                    for i in range(size)]
            queries[size][width] = _batch(keys, size)
    return queries


def expected(root: Path) -> dict[str, dict[str, dict]]:
    """Verify all frames once, keeping only the locations requested by these batches."""
    packs, total, _ = PROFILES["ceiling"]
    base, extra = divmod(total, packs)
    spans = [(p * base + min(p, extra), base + (p < extra)) for p in range(packs)]
    original = prior_queries(spans)
    queries = {}
    for size, batches in _queries(spans).items():
        if batches[packs] != original["spread"][size]:
            raise ValueError("Full width must replay the earlier spread trace")
        queries[size] = {shape: windows[size] for shape, windows in original.items()}
        for width in reversed(PACKS[:-1]):
            queries[size][f"p{width}"] = batches[width]
    counts, matches, _ = _lookup(root, spans, queries)
    return _groups(queries, counts, matches)


def expected_mixed(root: Path) -> dict[str, dict[str, dict]]:
    requests = {(size, p): (range(p), size, 4) for size, widths in MIXED.items() for p in widths}
    batches, suite, matches, counts = mixed_lookup(root, "mixed", requests)
    if suite != 2:
        raise ValueError("Unexpected mixed suite")
    queries = {size: {f"p{p}": batches[size, p] for p in widths} for size, widths in MIXED.items()}
    return _groups(queries, counts, matches)


def _groups(queries, counts, matches):
    packs = len(counts)
    ordinals = {pid: i for i, pid in enumerate(sorted(counts))}
    result = {}
    for size, batches in queries.items():
        result[str(size)] = {}
        for label, keys in batches.items():
            width = int(label[1:]) if label.startswith("p") else packs
            answer = _project(keys, 2, matches, counts)
            hits = Counter(ordinals[pid] for key in keys for pid, _ in matches[key])
            if (len(set(keys)) != size or answer["hits"] != size - size // 4 or len(hits) != width
                    or sum(hits.values()) != answer["locations"]):
                raise ValueError(f"{size}/{width} unexpected distinct key, hit or group count")
            packed = struct.pack(f"<{packs}I", *(hits[i] for i in range(packs)))
            result[str(size)][label] = dict(answer=answer, countsSha256=sha256(packed).hexdigest(),
                                            minRows=min(hits.values()), maxRows=max(hits.values()))
    return result
