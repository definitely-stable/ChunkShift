"""Independent query projections for the Pack v1 ceiling fixture."""

from hashlib import sha256
from pathlib import Path
import struct

from v1_locations_oracle import _flip, _project
from v1_pack_verifier import verify
from v1_scale import PROFILES


SIZES = (10_000, 16_000, 24_000, 31_250, 31_251, 40_000, 48_000, 64_000)


def _key(number):
    return sha256(number.to_bytes(8, "little")).digest()


def _candidates(spans):
    """Visit physical ordinals first, then numbered files, as in V1-SCALE.md."""
    limit = max(SIZES)
    spread, tail, bands = [], [], []
    for ordinal in range(max(count for _, count in spans)):
        for start, count in spans:
            if ordinal >= count:
                continue
            key = _key(start + ordinal)
            if len(spread) < limit:
                spread.append(key)
            if len(tail) < limit and key[0] >= 224:
                tail.append(key)
            if len(bands) < limit and key[0] & 7 == 0:
                bands.append(key)
            if len(spread) == len(tail) == len(bands) == limit:
                return dict(spread=spread, tail=tail, bands=bands)
    raise ValueError("Insufficient ceiling keys for the requested shapes")


def _batch(candidates, size):
    keys = sorted(candidates[:size])
    for i in range(3, size, 4):
        keys[i] = _flip(keys[i])
    keys.sort()
    return keys


def expected(root: Path) -> dict[str, dict[str, dict]]:
    """Verify each pack once, keeping only candidate keys and possible hits."""
    packs, total, _ = PROFILES["ceiling"]
    base, extra = divmod(total, packs)
    spans = [(p * base + min(p, extra), base + (p < extra)) for p in range(packs)]
    shapes = _candidates(spans)
    matches = {query: () for keys in shapes.values() for key in keys for query in (key, _flip(key))}
    counts = {}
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
            if key in matches:
                if matches[key]:
                    raise ValueError("Unexpected additional location in ceiling")
                row = struct.pack("<IQIIIH", frame.ordinal, frame.offset, frame.raw,
                                  frame.stored, frame.crc, frame.encoding)
                matches[key] = ((d.pack_id, row),)
        del pack

    ids = sorted(counts)
    results = {}
    for shape, candidates in shapes.items():
        results[shape] = {}
        for size in SIZES:
            keys = _batch(candidates, size)
            answer = _project(keys, 2, matches, counts)
            if len(set(keys)) != size or answer["hits"] != size - size // 4:
                raise ValueError(f"{shape}/{size} unexpected distinct key or hit count")
            touched = {pid for key in keys for pid, _ in matches[key]}
            results[shape][str(size)] = dict(answer=answer, skipped=[
                i for i, pid in enumerate(ids) if pid not in touched])
    return results
