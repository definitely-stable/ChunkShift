#!/usr/bin/env python3
"""Build the Pack v1 candidate fixtures directly from logical and encoded bytes."""

import argparse
import hashlib
import json
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "csm-fixtures"))
from blake3_reference import blake3

VECTORS = Path(__file__).with_name("v1-vectors") / "vectors.json"


def crc(data: bytes) -> int:
    """Bitwise Castagnoli, intentionally separate from the decoder's table."""
    state = 0xffffffff
    for byte in data:
        state ^= byte
        for _ in range(8):
            state = (state >> 1) ^ (0x82f63b78 if state & 1 else 0)
    return state ^ 0xffffffff


def fixture(name: str, image: bytes, verdict: str, **metadata) -> dict:
    return dict(name=name, fullVerify=verdict, physicalBytes=len(image),
                sha256OfSuppliedImage=hashlib.sha256(image).hexdigest(),
                packHex=image.hex(), **metadata)


def encode(name: str, suite: int, pack_id: bytes, items: list[tuple[bytes, bytes | None]],
           optional: int = 0) -> dict:
    """A None stored representation selects Raw, any bytes select ZstdSingleChunk."""
    if len(pack_id) != 32 or not items:
        raise ValueError("A test pack needs a 256-bit identity and at least one frame")
    identity = {1: blake3, 2: hashlib.sha256}[suite]
    header = struct.pack("<8sHHH2x32s16x", b"CSHPACK1", 1, 64, suite, pack_id)
    payload = bytearray()
    directory = bytearray()
    frames = []
    required = 0
    for ordinal, (raw, encoded) in enumerate(items):
        codec = int(encoded is not None)
        required |= codec
        stored = raw if encoded is None else encoded
        start = len(header) + len(payload)
        checksum = crc(stored)
        frames.append(dict(ordinal=ordinal, offset=start, rawHex=raw.hex(),
                           storedHex=stored.hex(), encoding=codec,
                           chunkId=identity(raw).hexdigest(), crc32c=f"{checksum:08x}"))
        payload.extend(stored)
        directory.extend(struct.pack("<QIIIH2x", start, len(raw), len(stored),
                                     checksum, codec))

    order = sorted(range(len(frames)), key=lambda n: frames[n]["chunkId"])
    keys = b"".join(struct.pack("<32sI", bytes.fromhex(frames[n]["chunkId"]), n)
                    for n in order)
    directory_start = len(header) + len(payload)
    keys_start = directory_start + len(directory)
    footer_start = keys_start + len(keys)
    metadata_crc = crc(header + directory + keys)
    footer = struct.pack("<8sIIQQQQQII", b"CSHPKFT1", len(items), metadata_crc,
                         len(payload), directory_start, len(directory),
                         keys_start, len(keys), required, optional)
    locator = struct.pack("<8sQIH2xQ", b"CSHPKTR1", footer_start, len(footer), 1,
                          footer_start + len(footer) + 40)
    tail_crc = crc(footer + locator)
    image = header + payload + directory + keys + footer + locator + struct.pack("<I4x", tail_crc)
    return fixture(name, image, "ACCEPT", suiteCode=suite, packId=pack_id.hex(),
                   requiredBits=required, optionalBits=optional,
                   metadataCrc32c=f"{metadata_crc:08x}", tailCrc32c=f"{tail_crc:08x}",
                   frames=frames, hashOrderOrdinals=order)


def reseal(image: bytearray, count: int) -> None:
    """Repair both outer checksums using the original geometry after a mutation."""
    start = len(image) - 104 - 60 * count
    struct.pack_into("<I", image, len(image) - 92, crc(image[:64] + image[start:-104]))
    struct.pack_into("<I", image, len(image) - 8, crc(image[-104:-8]))


def vectors() -> list[dict]:
    abc = encode("raw-abc", 2, bytes(range(32)), [(b"abc", None)])
    if abc["sha256OfSuppliedImage"] != "9096cf1f6c69181097e166de956cd54a70b92e9cdc6294a040b59d081e2c6506":
        raise RuntimeError("Independent abc digest checkpoint disagrees with the encoder")
    cases = [abc]

    # Fixed encodings avoid dependence on any particular compressor release.
    # The compressed block with checksum was produced by zstd 1.5.7 level 3.
    empty = bytes.fromhex("28b52ffd2000010000")
    literal = bytes.fromhex("28b52ffd2003190000616263")
    compressed = bytes.fromhex("28b52ffd6420008500004863617365203134340001001454cb11a0099ed9")
    expanded = b"case 144\x00" * 32
    mixed = [(b"x", None), (b"abc", literal), (b"", None), (expanded, compressed),
             (b"A" * 10, bytes.fromhex("28b52ffd200a53000041"))]  # 10 B RLE, raw == stored
    cases.append(encode("empty-zero-id", 2, bytes(32), [(b"", None)]))
    cases.append(encode("raw-blake3", 1, bytes([1]) * 32, [(b"abc", None), (b"a", None)]))
    for suite in (1, 2):
        cases.append(encode(f"mixed-{suite}", suite, bytes([2 + suite]) * 32, mixed))
    cases.append(encode("zstd-empty", 1, bytes([5]) * 32, [(b"", empty)]))
    cases.append(encode("optional-bits", 2, bytes([6]) * 32, [(b"abc", None)], 0xffffffff))
    for name, encoded in (
        ("zstd-window-limit", "28b52ffd805003000000190000616263"),
        ("zstd-window-mantissa-fcs8", "28b52ffdc04f0300000000000000190000616263"),
        ("zstd-multiblock", "28b52ffd2003080000611100006263"),
        ("zstd-unused-bit", "28b52ffd3003190000616263"),
    ):
        cases.append(encode(name, 2, bytes([len(cases)]) * 32, [(b"abc", bytes.fromhex(encoded))]))

    for name, offset, value in (
        ("header-version", 8, 2), ("reserved-header", 63, 1),
        ("gap", 67, 65), ("flags", 89, 1), ("codec", 87, 2),
        ("ordinal", 123, 1), ("spurious-feature", -48, 1),
        ("unknown-required", -45, 128), ("trailer-reserved", -1, 1),
    ):
        image = bytearray.fromhex(abc["packHex"])
        image[offset] = value
        reseal(image, 1)
        cases.append(fixture(name, image, "REJECT", reason=name))
    for name, offset in (("bad-tail", -8), ("bad-metadata", 16), ("bad-crc", 64)):
        image = bytearray.fromhex(abc["packHex"])
        image[offset] ^= 1
        cases.append(fixture(name, image, "REJECT", reason=name))
    image = bytearray.fromhex(abc["packHex"])
    image[66] ^= 1
    struct.pack_into("<I", image, 83, crc(image[64:67]))
    reseal(image, 1)
    cases.append(fixture("wrong-key", image, "REJECT", reason="logical digest"))
    image = bytearray.fromhex(next(c["packHex"] for c in cases if c["name"] == "mixed-1"))
    image[-48] = 0
    reseal(image, len(mixed))
    cases.append(fixture("missing-feature", image, "REJECT", reason="compressed without required bit"))

    # Malformed encoded bytes get correct outer CRCs so the rejection cannot
    # be explained by an unrelated physical checksum failure.
    for name, raw, encoded in (
        ("zstd-wrong-key", b"abd", literal),
        ("zstd-concat-empty", b"abc", literal + empty),
        ("zstd-trailing", b"abc", literal + b"\x00"),
        ("zstd-skippable", b"abc", bytes.fromhex("502a4d1800000000") + literal),
        ("zstd-short", b"abc", literal[:-1]),
        ("zstd-no-fcs", b"abc", bytes.fromhex("28b52ffd0000190000616263")),
        ("zstd-wrong-fcs", b"ab", literal),
        ("zstd-dict-zero", b"abc", bytes.fromhex("28b52ffd210003190000616263")),
        ("zstd-dict-id", b"abc", bytes.fromhex("28b52ffd210103190000616263")),
        ("zstd-reserved", b"abc", bytes.fromhex("28b52ffd2803190000616263")),
        ("zstd-window-above", b"abc", bytes.fromhex("28b52ffd805103000000190000616263")),
        ("zstd-reserved-block", b"abc", bytes.fromhex("28b52ffd20031f0000616263")),
        ("zstd-rle-empty-window", b"", bytes.fromhex("28b52ffd200003000041")),
        ("zstd-underrun", b"abc", bytes.fromhex("28b52ffd20031100006162")),
        ("zstd-overrun", b"abc", bytes.fromhex("28b52ffd200308000061190000626364")),
        ("zstd-checksum", expanded, compressed[:-1] + bytes([compressed[-1] ^ 1])),
        ("zstd-invalid-compressed", b"abc", bytes.fromhex("28b52ffd20030d0000ff")),
        # Compressed block decodes 1025 bytes despite a 1024-byte window.
        ("zstd-block-expansion", b"A" * 1025, bytes.fromhex("28b52ffd400001034d00001041410100fc2b8005")),
    ):
        case = encode(name, 2, bytes([len(cases)]) * 32, [(raw, encoded)])
        cases.append(fixture(name, bytes.fromhex(case["packHex"]), "REJECT", reason=name))
    # zstd 1.5.7 level 3 with raw history produces a frame that does not
    # declare a Dictionary_ID. The previous frame must not supply history.
    history = bytes(range(128))
    first = bytes.fromhex("28b52ffd2080010400") + history
    dependent = bytes.fromhex("28b52ffd203b3d0000000100f0a50004")
    case = encode("zstd-history", 2, bytes([len(cases)]) * 32,
                  [(history, first), (history[5:64], dependent)])
    cases.append(fixture("zstd-history", bytes.fromhex(case["packHex"]), "REJECT",
                         reason="implicit cross-frame history"))
    return cases


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help="explicitly replace golden fixtures")
    mode.add_argument("--verify", action="store_true", help="compare without modifying files")
    args = parser.parse_args()
    cases = vectors()
    data = (json.dumps({"status": "Pack v1 Fixed24 CANDIDATE", "cases": cases},
                       indent=2) + "\n").encode()
    if args.write:
        VECTORS.write_bytes(data)
    elif data != VECTORS.read_bytes():
        raise SystemExit("Pack v1 vectors differ. Inspect the compatibility change.")
    print(f"Pack v1: {len(cases)} vectors, SHA-256 {hashlib.sha256(data).hexdigest()}")


if __name__ == "__main__":
    main()
