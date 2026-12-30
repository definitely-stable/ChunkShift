"""Independent query results and touched pack groups for the Pack v1 cache traces."""

from itertools import accumulate
from pathlib import Path
import struct

from v1_locations_oracle import _flip, _project
from v1_pack_verifier import HASH, verify
from v1_scale import PROFILES


def _batch(files, starts, suite, copies, prefix):
    # V1-SCALE.md places both copies at the same ordinal in adjacent
    # packs. All windows include whole pairs. Finish the last round so
    # even a duplicate immediately after the 1000th key gets checked.
    distinct = {}
    for i in range((2000 + len(files) - 1) // len(files)):
        for p in files:
            if i >= starts[p + 1] - starts[p]:
                continue
            if i == len(prefix[p]):
                shared = copies and i % 5 == 0
                owner = p - 1 if shared and p % 2 else p
                raw = (starts[owner] + i).to_bytes(8, "little")
                if shared:
                    raw += bytes(1016)
                prefix[p].append(HASH[suite](raw).digest())
            distinct[prefix[p][i]] = None
        if len(distinct) >= 1000:
            break
    if len(distinct) < 1000:
        raise ValueError("Insufficient distinct keys in the query window")
    keys = sorted(list(distinct)[:1000])
    for i in range(3, 1000, 4):
        keys[i] = _flip(keys[i])
    return sorted(keys)


def expected(root: Path, profile: str) -> dict[str, list[dict]]:
    """Verify each numbered pack once, retaining only requested locations."""
    if profile not in ("mixed", "ceiling", "blake"):
        raise ValueError("Unknown cache profile")
    packs, total, copies = PROFILES[profile]
    suite = 1 if profile == "blake" else 2
    count, extra = divmod(total, packs)
    starts = list(accumulate((count + (p < extra) for p in range(packs)), initial=0))
    base, wide = (572, 544) if profile == "ceiling" else (0, 0)
    traces = {
        "repeat": [range(base, base + 8)] * 4,
        "slide": [range(base + shift, base + shift + 8) for shift in (0, 2, 4, 0)],
        "wide": [range(wide, wide + min(64, packs))] * 4,
    }
    prefix = [[] for _ in range(packs)]
    windows = dict.fromkeys(files for trace in traces.values() for files in trace)
    batches = {files: _batch(files, starts, suite, copies, prefix) for files in windows}
    matches = {key: [] for keys in batches.values() for key in keys}

    counts = {}
    alternatives = {}
    for p in range(packs):
        with (root / f"{p}.pack").open("rb") as source:
            pack = verify(source)
        d = pack.descriptor
        if d.suite != suite or d.count != starts[p + 1] - starts[p] or d.pack_id in counts:
            raise ValueError(f"{profile}/{p} unexpected pack geometry or identity")
        counts[d.pack_id] = d.count
        for frame in pack.frames:
            i = frame.ordinal
            key = frame.chunk_id
            if i < len(prefix[p]) and key != prefix[p][i]:
                raise ValueError(f"{profile}/{p}/{i} wrong fixture key")
            shared = copies and i % 5 == 0
            if frame.encoding != (p % 2 if shared else 0):
                raise ValueError(f"{profile}/{p}/{i} unexpected encoding")
            if shared:
                if p % 2 == 0:
                    alternatives[i] = key
                elif alternatives.pop(i) != key:
                    raise ValueError(f"{profile}/{p}/{i} mismatched alternate copy")
            if key in matches:
                row = struct.pack("<IQIIIH", i, frame.offset, frame.raw, frame.stored,
                                  frame.crc, frame.encoding)
                matches[key].append((d.pack_id, row))
        del pack

    ordinals = {pack_id: i for i, pack_id in enumerate(sorted(counts))}

    def result(keys):
        touched = {pack_id for key in keys for pack_id, _ in matches[key]}
        groups = [[ordinals[pack_id], counts[pack_id]] for pack_id in sorted(touched)]
        return dict(answer=_project(keys, suite, matches, counts), groups=groups)

    return {name: [result(batches[files]) for files in trace] for name, trace in traces.items()}
