"""Independent query results and touched pack groups for Pack v1 cache and batch studies."""

from itertools import accumulate
from pathlib import Path
import struct

from v1_locations_oracle import _flip, _project
from v1_pack_verifier import HASH, verify
from v1_scale import PROFILES


def _batch(files, starts, suite, copies, prefix, size=1000, flip_every=4):
    # V1-SCALE.md places both copies at the same ordinal in adjacent
    # packs. All windows include whole pairs. Finish the last round so
    # even a duplicate immediately after the last requested key gets checked.
    distinct = {}
    for i in range((2 * size + len(files) - 1) // len(files)):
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
        if len(distinct) >= size:
            break
    if len(distinct) < size:
        raise ValueError("Insufficient distinct keys in the query window")
    keys = sorted(list(distinct)[:size])
    if not flip_every:
        return keys
    for i in range(flip_every - 1, size, flip_every):
        keys[i] = _flip(keys[i])
    return sorted(keys)


def _wide(profile):
    if profile not in ("mixed", "ceiling", "blake"):
        raise ValueError("Unknown cache profile")
    start = 544 if profile == "ceiling" else 0
    return range(start, start + min(64, PROFILES[profile][0]))


def expected(root: Path, profile: str) -> dict[str, list[dict]]:
    """Four steps per trace, with the original 1000-key mix."""
    base = 572 if profile == "ceiling" else 0
    traces = {
        "repeat": [range(base, base + 8)] * 4,
        "slide": [range(base + shift, base + shift + 8) for shift in (0, 2, 4, 0)],
        "wide": [_wide(profile)] * 4,
    }
    requests = {(name, i): (files, 1000, 4) for name, trace in traces.items()
                for i, files in enumerate(trace)}
    answers = _answers(root, profile, requests)
    return {name: [answers[name, i] for i in range(len(trace))] for name, trace in traces.items()}


def expected_batches(root: Path, profile: str) -> dict[str, dict]:
    """Vary the count and hit ratio over the same files as the wide trace."""
    files = _wide(profile)
    requests = {str(size): (files, size, 4) for size in (1, 2, 8, 32, 128, 1000)}
    if profile != "blake":
        requests["10000"] = (files, 10000, 4)
    requests["hit128"] = (files, 128, 0)
    requests["miss128"] = (files, 128, 1)
    return _answers(root, profile, requests)


def _lookup(root, profile, requests):
    """Verify each numbered pack once, retaining only requested locations."""
    packs, total, copies = PROFILES[profile]
    suite = 1 if profile == "blake" else 2
    count, extra = divmod(total, packs)
    starts = list(accumulate((count + (p < extra) for p in range(packs)), initial=0))
    prefix = [[] for _ in range(packs)]
    batches = {name: _batch(files, starts, suite, copies, prefix, size, flip)
               for name, (files, size, flip) in requests.items()}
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

    return batches, suite, matches, counts


def _answers(root, profile, requests):
    batches, suite, matches, counts = _lookup(root, profile, requests)
    ordinals = {pack_id: i for i, pack_id in enumerate(sorted(counts))}

    def result(keys):
        touched = {pack_id for key in keys for pack_id, _ in matches[key]}
        groups = [[ordinals[pack_id], counts[pack_id]] for pack_id in sorted(touched)]
        return dict(answer=_project(keys, suite, matches, counts), groups=groups)

    return {name: result(keys) for name, keys in batches.items()}
