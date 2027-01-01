"""Verify equal Pack v1 partitions of one fixed logical corpus and query set."""

from collections import Counter
from hashlib import sha256
from pathlib import Path
import struct

from v1_locations_oracle import _project
from v1_pack_verifier import verify
from v1_threshold_oracle import _batch, _key


PACKS = (64, 128, 256, 512, 1024)
N = 131_072


def batches() -> dict[str, list[bytes]]:
    """Choose object numbers independently of all physical partitions."""
    result = {}
    for name, size, origin in (("spread32", 32_000, 137), ("stripes32", 32_000, 137),
                              ("spread48", 48_000, 701)):
        selected = []
        for i in range(N):
            key = _key((origin + 405 * i) % N)
            if name == "stripes32" and key[0] % 8 not in (3, 4):
                continue
            selected.append(key)
            if len(selected) == size:
                break
        if len(selected) != size:
            raise ValueError(f"{name} insufficient candidates")
        keys = _batch(selected, size)
        if len(set(keys)) != size:
            raise ValueError(f"{name} duplicate query")
        result[name] = keys
    return result


def _case(keys, matches, counts):
    answer = _project(keys, 2, matches, counts)
    if answer["hits"] != 3 * len(keys) // 4 or answer["packs"] != len(counts):
        raise ValueError("Unexpected hit rate or pack coverage")
    queries = sha256()
    logical = sha256()
    hits = Counter()
    for key in keys:
        rows = matches[key]
        queries.update(key)
        logical.update(key)
        logical.update(b"\x01" if rows else b"\x00")
        for pack_id, _ in rows:
            hits[pack_id] += 1
    sizes = [hits[pack_id] for pack_id in sorted(counts)]
    packed = struct.pack(f"<{len(sizes)}I", *sizes)
    return dict(answer=answer, countsSha256=sha256(packed).hexdigest(),
                minRows=min(sizes), maxRows=max(sizes),
                querySha256=queries.hexdigest(), logicalSha256=logical.hexdigest())


def expected(root: Path, packs: int) -> dict:
    """Verify once in expected PackId order, retaining only queried locations."""
    if type(packs) is not int or packs not in PACKS:
        raise ValueError("Unknown partition count")
    width = N // packs
    order = sorted((sha256(f"scale-v1/layout{packs}/{p}".encode()).digest(), p)
                   for p in range(packs))
    workloads = batches()
    matches = {key: () for keys in workloads.values() for key in keys}
    counts = {}
    digest = sha256()
    physical = decoded = 0
    for pack_id, p in order:
        with (root / f"{p}.pack").open("rb") as source:
            pack = verify(source)
        d = pack.descriptor
        if d.pack_id != pack_id or d.suite != 2 or d.count != width or pack_id in counts:
            raise ValueError(f"layout{packs}/{p} wrong pack identity or geometry")
        counts[pack_id] = d.count
        physical += d.physical
        # Same comparison stream as v1_scale_oracle.project.
        digest.update(d.pack_id)
        digest.update(d.digest)
        digest.update(struct.pack("<HQI", d.suite, d.physical, d.count))
        for i, frame in enumerate(pack.frames):
            key = frame.chunk_id
            if frame.ordinal != i or frame.encoding or frame.raw != 8 or key != _key(p * width + i):
                raise ValueError(f"layout{packs}/{p}/{i} wrong fixture object")
            row = struct.pack("<IQIIIH", i, frame.offset, frame.raw, frame.stored,
                              frame.crc, frame.encoding)
            digest.update(key)
            digest.update(row)
            decoded += frame.raw
            if key in matches:
                if matches[key]:
                    raise ValueError("Unexpected additional location")
                matches[key] = ((pack_id, row),)
        del pack
    observed = dict(mapSha256=digest.hexdigest(), packs=len(counts), locations=sum(counts.values()),
                    physicalBytes=physical, decodedBytes=decoded, zstdFrames=0)
    cases = {name: _case(keys, matches, counts) for name, keys in workloads.items()}
    return dict(observed=observed, cases=cases)
