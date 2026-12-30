"""Independent query projection for the deterministic Pack v1 scale fixtures."""

from hashlib import sha256
from pathlib import Path
import struct

from v1_pack_verifier import HASH, verify
from v1_scale import PROFILES


def _flip(key):
    return key[:-1] + bytes([key[-1] ^ 1])


def _queries(counts, suite, copies, largest):
    # V1-SCALE.md defines the raw bytes. Generate just the query prefix so
    # a single verification pass can find every hit, even for flipped keys.
    # Copies occupy the same ordinal in paired packs. At most two locations
    # share a key, so ceil(2 * largest / packs) complete rounds suffice.
    starts = []
    start = 0
    for count in counts:
        starts.append(start)
        start += count
    prefix = [[] for _ in counts]
    distinct = {}
    for ordinal in range((2 * largest + len(counts) - 1) // len(counts)):
        for p, count in enumerate(counts):
            if ordinal >= count:
                continue
            shared = copies and ordinal % 5 == 0
            owner = p - 1 if shared and p % 2 else p
            raw = (starts[owner] + ordinal).to_bytes(8, "little")
            if shared:
                raw += bytes(1016)
            key = HASH[suite](raw).digest()
            prefix[p].append(key)
            distinct[key] = None
        if len(distinct) >= largest:
            break
    if len(distinct) < largest:
        raise ValueError("Insufficient distinct keys in the query prefix")

    point = prefix[0][1]
    scenarios = {"point": [point], "miss": [_flip(point)]}
    if copies:
        scenarios["copy"] = [prefix[0][0]]
    ordered = list(distinct)
    for q in (1000, 10000):
        if q <= largest:
            batch = sorted(ordered[:q])
            for i in range(3, q, 4):
                batch[i] = _flip(batch[i])
            scenarios[f"batch{q}"] = sorted(batch)
    return prefix, scenarios


def _project(keys, suite, matches, counts):
    digest = sha256()
    touched = set()
    hits = locations = 0
    for key in keys:
        rows = matches[key]
        digest.update(struct.pack("<H32sI", suite, key, len(rows)))
        hits += bool(rows)
        locations += len(rows)
        for pack_id, row in sorted(rows):
            touched.add(pack_id)
            digest.update(pack_id)
            digest.update(row)
    frames = sum(counts[pack_id] for pack_id in touched)
    fixed = 168 * len(touched)
    return dict(queries=len(keys), hits=hits, locations=locations, packs=len(touched),
                indexBytes=fixed + 60 * frames, cacheBytes=fixed + 64 * frames,
                resultSha256=digest.hexdigest())


def expected(root: Path, profile: str) -> dict[str, dict]:
    """Verify each numbered pack once and retain only requested locations."""
    if profile not in ("single", "many", "blake", "mixed", "ceiling"):
        raise ValueError("Unknown location profile")
    packs, total, copies = PROFILES[profile]
    suite = 1 if profile == "blake" else 2
    base, extra = divmod(total, packs)
    counts = [base + (p < extra) for p in range(packs)]
    prefix, scenarios = _queries(counts, suite, copies, 1000 if profile == "blake" else 10000)
    matches = {key: [] for keys in scenarios.values() for key in keys}
    by_id = {}
    encoded = 0
    for p, count in enumerate(counts):
        with (root / f"{p}.pack").open("rb") as source:
            pack = verify(source)
        d = pack.descriptor
        if d.suite != suite or d.count != count or d.pack_id in by_id:
            raise ValueError(f"{profile}/{p} unexpected pack geometry or identity")
        by_id[d.pack_id] = count
        for frame in pack.frames:
            i = frame.ordinal
            if i < len(prefix[p]) and frame.chunk_id != prefix[p][i]:
                raise ValueError(f"{profile}/{p}/{i} wrong fixture key")
            encoded += frame.encoding == 1
            if frame.chunk_id in matches:
                row = struct.pack("<IQIIIH", i, frame.offset, frame.raw, frame.stored,
                                  frame.crc, frame.encoding)
                matches[frame.chunk_id].append((d.pack_id, row))
        del pack
    if encoded != copies:
        raise ValueError(f"{profile} unexpected zstd location count")
    return {name: _project(keys, suite, matches, by_id) for name, keys in scenarios.items()}
