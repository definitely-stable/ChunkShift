"""Independent Python 3.14 fixture parser; no C# writer/reader trust."""
import hashlib
import json
from pathlib import Path
import struct
import sys
from compression import zstd

LENGTHS = (32768, 65536, 32768, 262144, 65536, 131072, 16384)
NEGATIVE = {"seal", "truncated", "magic", "suite", "suite-mismatch", "bound", "group-count",
            "chunk-count", "total-raw", "header-reserved", "group-raw", "group-stored",
            "group-chunks", "encoding", "group-crc", "group-reserved", "chunk-length",
            "logical-key", "zstd-magic-resealed", "zstd-trailing-resealed", "pack-trailing-resealed"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def fixture(n, i):
    return (bytes([i + 1]) * n if i % 2 == 0 else
            b"".join(hashlib.sha256(struct.pack("<ii", i, j)).digest() for j in range(n // 32)))


def crc32c(data):
    crc = 0xffffffff
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ (0x82f63b78 if crc & 1 else 0)
    return crc ^ 0xffffffff


def inspect(path, suite, lane):
    require(156 <= path.stat().st_size <= 40 * 1048576, "physical cap")
    image = path.read_bytes()
    require(hashlib.sha256(image[:-32]).digest() == image[-32:], "seal")
    magic, sid, bound, groups, count, raw_total, reserved = struct.unpack_from("<8s6I", image)
    require(magic == b"CSCLAB01" and sid == (2 if suite == "sha256" else 1)
            and bound == (1048576 if lane == "C3" else 262144)
            and 0 < groups <= count == len(LENGTHS) and raw_total == sum(LENGTHS)
            and reserved == 0, "header")
    pos, payload, raw_groups = 32, 0, 0
    chunks = []
    for _ in range(groups):
        raw, stored, n, encoding, crc, reserved = struct.unpack_from("<6I", image, pos)
        pos += 24
        require(0 < stored <= raw <= bound and 0 < n <= count - len(chunks)
                and reserved == 0 and encoding in (0, 1), "group")
        require(lane not in ("R0", "C1") or n == 1, "single")
        entries = [struct.unpack_from("<32sI", image, pos + j * 36) for j in range(n)]
        pos += 36 * n
        require(pos + stored <= len(image) - 32, "extent")
        body = image[pos:pos + stored]
        pos += stored
        payload += stored
        require(crc32c(body) == crc, "crc")
        if encoding == 0:
            require(stored == raw, "raw extent")
            decoded = body
            raw_groups += 1
        else:
            require(lane != "R0" and stored < raw, "compressed extent")
            decoder = zstd.ZstdDecompressor()
            decoded = decoder.decompress(body, max_length=raw + 1)
            require(decoder.eof and not decoder.unused_data and len(decoded) == raw, "zstd extent")
        offset = 0
        for key, size in entries:
            i = len(chunks)
            require(size == LENGTHS[i] and decoded[offset:offset+size] == fixture(size, i), "fixture bytes")
            content = decoded[offset:offset+size]
            sha = hashlib.sha256(content).hexdigest()
            require(suite != "sha256" or key.hex() == sha, "SHA256 key")
            chunks.append(dict(Key=key.hex(), Length=size, Sha256=sha))
            offset += size
        require(offset == raw, "coverage")
    require(pos == len(image) - 32 and len(chunks) == count and len({c["Key"] for c in chunks}) == count,
            "final geometry")
    metadata = 64 + 24 * groups + 36 * count
    require(len(image) == payload + metadata, "physical ledger")
    return dict(PhysicalBytes=len(image), PayloadBytes=payload, MetadataBytes=metadata,
                Groups=groups, RawGroups=raw_groups, RawBytes=raw_total, Chunks=chunks)


def main():
    root = Path(sys.argv[1])
    doc = json.loads((root / "result.json").read_text(encoding="utf-8"))
    require(doc["phase"] == "A1A_SYNTHETIC_ONLY", "phase")
    expected = {(s, l) for s in ("sha256", "blake3") for l in ("R0", "C1", "C2", "C3")}
    require(len(doc["rows"]) == 8 and {(r["suite"], r["lane"]) for r in doc["rows"]} == expected, "coverage")
    require(len(doc["negatives"]) == 2 * len(NEGATIVE) and set(doc["negatives"]) ==
            {s + ":" + n for s in ("sha256", "blake3") for n in NEGATIVE}, "negative coverage")
    audit = []
    for row in doc["rows"]:
        s, l = row["suite"], row["lane"]
        file = f"{s}-{l}.cslab"
        require(row["file"] == file, "file identity")
        path = root / file
        actual = inspect(path, s, l)
        require(actual == row["result"], "independent ledger differs")
        audit.append(dict(suite=s, lane=l, file=file, sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                          physical_bytes=actual["PhysicalBytes"], payload_bytes=actual["PayloadBytes"],
                          metadata_bytes=actual["MetadataBytes"]))
    (root / "audit.json").write_text(json.dumps(dict(phase="A1A_SYNTHETIC_ONLY", rows=audit,
        negative_count=len(doc["negatives"])), indent=2), encoding="utf-8")
    print("8/8 independent fixture parses; 42/42 C# negative cases reported; no performance claim")


if __name__ == "__main__":
    main()
