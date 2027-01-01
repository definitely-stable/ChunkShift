"""Audit index-billion. The GIC alone is never a publishable repository."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import struct

from v1_scale import require
from v1_segment_oracle import Limits, read_catalog
from v1_segments import PART, token


def pack(number):
    return struct.pack("<32s32sQI", token(number, 2), token(number, 3), 244168, 4000)


def expected_outputs(segments):
    digest = sha256()
    for slot in range(segments):
        for query, relative in [(0, 0), (2, 3999), (3, 4000), (4, 250000), (6, 499999)]:
            rank = PART * slot + relative
            number, ordinal = divmod(rank, 4000)
            digest.update(struct.pack("<I", slot * 8 + query) + token(rank) + pack(number))
            digest.update(struct.pack("<IQIIIH", ordinal, 64 + ordinal, 1, 1, 0x527D5351, 0))
    return digest.hexdigest()


def check_sample(blob, entry, slot):
    require(len(blob) == entry.size and blob[-32:] == entry.digest ==
            sha256(memoryview(blob)[:-32]).digest(), "Sample length, footer or pin")
    require(blob[:64] == struct.pack("<8sHHHHIII36x", b"CSGIDX01", 1, 64, 2, 0, PART, 0, 125),
            "Sample header")
    # The fixture has no alternates. Independently reconstruct every column.
    cursor = 64
    for i in range(PART):
        require(blob[cursor:cursor + 32] == token(slot * PART + i), "Sample key")
        cursor += 32
    for p in range(125):
        require(blob[cursor:cursor + 16000] == struct.pack("<I", p) * 4000, "Sample PackOrdinal")
        cursor += 16000
    for fmt, values in (("I", range(4000)), ("Q", range(64, 4064)), ("I", [1]), ("I", [1]),
                        ("I", [0x527D5351]), ("H", [0])):
        stride = struct.pack(f"<{len(values)}{fmt}", *values)
        column = stride * (PART // len(values))
        require(blob[cursor:cursor + len(column)] == column, "Sample frame column")
        cursor += len(column)
    require(blob[cursor:-32] == b"".join(pack(slot * 125 + p) for p in range(125)), "Sample PackTable")


def audit(data, directory):
    count = data["segments"]
    require(type(count) is int and 1 <= count <= 2000, "Invalid segment count")
    gix = 96 + 62 * PART + 76 * 125
    gic = 96 + 112 * count
    samples = {0, count // 2, count - 1}
    expected = dict(keys=PART * count, packRows=125 * count, packTableBytes=76 * 125 * count,
                    logicalIndexBytes=gic + gix * count, catalogBytes=gic, generatedBytes=gix * count,
                    retainedFiles=len(samples), queries=8 * count, hits=5 * count, misses=3 * count,
                    maximumResidentBytes=gix, segmentsOpened=count, bytesOpened=gix * count,
                    imageBytes=gix * count, parsedBytes=gix * count, outputSha256=expected_outputs(count))
    for key, value in expected.items():
        require(data[key] == value, f"Mismatch in {key}")
    require(0 < data["finish"]["peak"] <= 1 << 30, "Peak memory")
    pin = bytes.fromhex(data["catalog"])
    limits = Limits(total_rows=PART * count, total_bytes=gic + gix * count)
    parent, entries = read_catalog((directory / (pin.hex() + ".gic")).read_bytes(), pin, limits)
    require(parent is None and len(entries) == count, "Catalog shape")
    require(len(list(directory.glob("*.gix"))) == len(samples), "Unexpected retained images")
    for slot, entry in enumerate(entries):
        require((entry.level, entry.suite, entry.keys, entry.copies, entry.packs) ==
                (1, 2, PART, 0, 125), "Invalid projection")
        require((entry.first, entry.last) == (token(PART * slot), token(PART * (slot + 1) - 1)),
                "Invalid key bounds")
        if slot in samples:
            path = directory / (entry.digest.hex() + ".gix")
            require(path.stat().st_size == gix, "Wrong sample size")
            check_sample(path.read_bytes(), entry, slot)
    return dict(catalog=data["catalog"], segments=count, sampledKeys=PART * len(samples),
                outputSha256=expected["outputSha256"], retainedSlots=sorted(samples))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("result", type=Path)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    print(json.dumps(audit(json.loads(args.result.read_text()), args.directory), indent=2))
