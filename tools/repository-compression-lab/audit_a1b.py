"""Independent CSCLAB02 parser/native decoder; real images stay on runner."""
import hashlib
from pathlib import Path
import struct
from compression import zstd

MIB = 1048576


def require(ok, message):
    if not ok:
        raise ValueError(message)


def make_crc_table():
    table = []
    for i in range(256):
        c = i
        for _ in range(8):
            c = (c >> 1) ^ (0x82f63b78 if c & 1 else 0)
        table.append(c)
    return table


CRC = make_crc_table()


def crc32c(body):
    state = 0xffffffff
    for b in body:
        state = CRC[(state ^ b) & 255] ^ (state >> 8)
    return state ^ 0xffffffff


def parse_image(path, suite, output, lane):
    # At most one bounded image and one bounded decoded group resident.
    require(269 <= path.stat().st_size <= 40 * MIB, "physical cap")
    image = path.read_bytes()
    require(hashlib.sha256(image[:-32]).digest() == image[-32:], "seal")
    magic, sid, bound, gcount, ncount, raw_total, reserved, payload, gs, pad = struct.unpack_from("<8s6i2q16s", image)
    require(magic == b"CSCLAB02" and sid == (2 if suite == "sha256" else 1)
            and bound == (MIB if lane == "C3" else 262144) and 0 < gcount <= ncount <= 8192
            and 0 < raw_total <= 32 * MIB and reserved == 0 and not any(pad), "header")
    cs, hs = gs + 32 * gcount, gs + 32 * gcount + 32 * ncount
    foot = len(image) - 104
    require(0 < payload <= raw_total and gs == 64 + payload and hs + 36 * ncount == foot, "index geometry")
    fm, extent, fg, fc, fh, fgc, fnc, fr, fb, fp = struct.unpack_from("<8s4q4i16s", image, foot)
    require((fm, extent, fg, fc, fh, fgc, fnc, fr, fb) ==
            (b"CSCLEND2", len(image), gs, cs, hs, gcount, ncount, raw_total, bound)
            and not any(fp), "footer")
    keys = [None] * ncount
    prior = None
    for i in range(ncount):
        key, ordinal = struct.unpack_from("<32si", image, hs + i * 36)
        require(0 <= ordinal < ncount and keys[ordinal] is None and (prior is None or prior < key), "hash index")
        keys[ordinal] = key.hex()
        prior = key
    cursor, ordinal, raw_seen, raw_groups = 64, 0, 0, 0
    locations = {}
    for g in range(gcount):
        offset, stored, raw, first, count, encoding, crc = struct.unpack_from("<q5iI", image, gs + 32 * g)
        require(offset == cursor and 0 < stored <= raw <= bound and cursor + stored <= gs
                and first == ordinal and 0 < count <= ncount - ordinal and raw_seen + raw <= raw_total
                and (lane != "C1" or count == 1), "group geometry")
        body = image[cursor:cursor + stored]
        require(crc32c(body) == crc, "stored CRC")
        if encoding == 0:
            require(stored == raw, "raw extent")
            decoded = body
            raw_groups += 1
        else:
            require(encoding == 1 and stored < raw, "encoding")
            decoder = zstd.ZstdDecompressor()
            decoded = decoder.decompress(body, max_length=raw + 1)
            require(decoder.eof and not decoder.unused_data and len(decoded) == raw, "zstd extent")
        within = 0
        for i in range(first, first + count):
            gi, start, length, reserved = struct.unpack_from("<3i20s", image, cs + 32 * i)
            require(gi == g and start == within and 0 < length <= 262144 and within + length <= raw
                    and not any(reserved), "chunk geometry")
            chunk = decoded[within:within + length]
            key = keys[i]
            require(key not in locations and (suite != "sha256" or hashlib.sha256(chunk).hexdigest() == key),
                    "logical key")
            locations[key] = (raw_seen + within, length)
            within += length
        require(within == raw, "raw group coverage")
        output.write(decoded)
        raw_seen += raw
        ordinal += count
        cursor += stored
    require(cursor == gs and ordinal == ncount and raw_seen == raw_total, "full coverage")
    return dict(Physical=len(image), Payload=payload, Metadata=len(image) - payload, Groups=gcount,
                RawGroups=raw_groups, Chunks=ncount, RawPayload=raw_total,
                Sha256=hashlib.sha256(image).hexdigest()), locations


def audit_real(root, rows, occurrences, spec, suite):
    require(len(occurrences) == rows[0]["logical_occurrences"] and
            sum(o["length"] for o in occurrences) == spec["bytes"], "occurrence ledger")
    paths = sorted(p.name for p in root.glob("*.cslab2"))
    expected = sorted(f"{r['lane']}-{p['Pack']}.cslab2" for r in rows[1:] for p in r["packs"])
    require(paths == expected, "candidate image set")
    reports = []
    for row in rows[1:]:
        lane = row["lane"]
        maps, streams, temporary = {}, {}, []
        try:
            for p in row["packs"]:
                idx = p["Pack"]
                image = root / f"{lane}-{idx}.cslab2"
                decoded_path = root / f"{lane}-{idx}.decoded"
                temporary.append(decoded_path)
                with decoded_path.open("xb") as out:
                    actual, locations = parse_image(image, suite, out, lane)
                expected_pack = dict(Physical=p["CandidatePhysical"], Payload=p["CandidatePayload"],
                    Metadata=p["CandidateMetadata"], Groups=p["Groups"], RawGroups=p["RawGroups"],
                    Chunks=p["Chunks"], RawPayload=p["RawPayload"], Sha256=p["CandidateSha256"])
                require(actual == expected_pack and decoded_path.stat().st_size == p["RawPayload"], "independent image ledger")
                maps[idx] = locations
                streams[idx] = decoded_path.open("rb")
            seen = set()
            restored = hashlib.sha256()
            length = 0
            for o in occurrences:
                idx, key, expected_length = o["pack"], o["key"], o["length"]
                off, n = maps[idx][key]
                require(n == expected_length, "occurrence extent")
                stream = streams[idx]
                stream.seek(off)
                chunk = stream.read(n)
                require(len(chunk) == n, "decoded extent")
                restored.update(chunk)
                length += n
                seen.add((idx, key))
            require(length == spec["bytes"] and restored.hexdigest() == spec["sha256"]
                    and len(seen) == sum(len(m) for m in maps.values()) == row["unique_frames"],
                    "independent source restoration")
            reports.append(dict(lane=lane, source_sha256=restored.hexdigest(), restored_bytes=length,
                                images=len(maps), chunks=len(seen)))
        finally:
            for stream in streams.values():
                stream.close()
            for path in temporary:
                path.unlink(missing_ok=True)
    return reports
