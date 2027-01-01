#!/usr/bin/env python3
"""Check Pack v1 examples and seeded cases against the oracle and a JSON Lines verifier."""

import argparse
from collections import Counter
from compression import zstd
import hashlib
import io
import itertools
import json
from pathlib import Path
import random
import struct
import subprocess
import sys

from v1_pack_verifier import InvalidPack, export, verify
from v1_vectors import VECTORS, crc, encode, reseal


def load_examples(path: Path) -> list[dict]:
    # The JSON fixture files and local verifier command are trusted lab inputs.
    cases = json.loads(path.read_bytes())["cases"]
    if not cases or len({case["name"] for case in cases}) != len(cases):
        raise ValueError(f"{path}: missing cases or duplicate name")
    for case in cases:
        image = bytes.fromhex(case["packHex"])
        if (case["sha256OfSuppliedImage"] != hashlib.sha256(image).hexdigest()
                or case.get("physicalBytes", len(image)) != len(image)
                or case["fullVerify"] not in ("ACCEPT", "REJECT")):
            raise ValueError(f'{path}: wrong fixture identity or verdict for {case["name"]}')
    return cases


def check_reproduction(path: Path, golden: list[dict]) -> None:
    def keyed(cases):
        return {case["name"]: bytes.fromhex(case["packHex"]) for case in cases}
    expected = keyed(case for case in golden
                     if case["fullVerify"] == "ACCEPT" and not case["optionalBits"])
    actual = load_examples(path)
    if any(c["fullVerify"] != "ACCEPT" for c in actual) or keyed(actual) != expected:
        raise ValueError(f"{path}: C# must reproduce every positive writer fixture byte for byte")


def check_case(image: bytes, verdict: str | None, fields: dict | None = None) -> dict:
    try:
        if fields is None:
            result = verify(io.BytesIO(image))
        else:
            output = io.BytesIO()
            result = export(io.BytesIO(image), output)
    except InvalidPack:
        if verdict == "ACCEPT":
            raise
        return {"fullVerify": "REJECT"}
    if verdict == "REJECT":
        raise ValueError("Unexpected acceptance by the reference decoder")
    if fields is not None:
        # Reconstruct the image from the actual uncompressed bytes plus the
        # exact stored representations. Never compare two encoders' choices.
        d = result.descriptor
        items = []
        output.seek(0)
        for f in result.frames:
            stored = image[f.offset:f.offset + f.stored] if f.encoding else None
            items.append((output.read(f.raw), stored))
        optional = int.from_bytes(image[-44:-40], "little")
        reconstructed = encode(fields["name"], d.suite, d.pack_id, items, optional)
        for name, value in reconstructed.items():
            if name in fields and fields[name] != value:
                raise ValueError(f"Fixture {fields['name']}: mismatch in {name}")
    return result.report()


# Cycle through categories so even a short run exercises deep paths. Each
# case has an independent seed. Structural changes repair outer CRCs.
MUTATIONS = (
    "raw", "mixed", "id-change", "optional", "zstd", "zero", "equivalent",
    "flags", "unknown-codec", "required", "missing-required", "suite", "header",
    "footer", "trailer", "version", "reserved", "bad-count", "bad-extent", "overflow",
    "gap", "overlap", "descending", "past-end", "raw-length", "raw-expansion",
    "ordinal-range", "ordinal-repeat", "ordinal-swap", "duplicate-key", "key-order",
    "crc", "logical", "zstd-logical", "zstd-checksum", "zstd-second", "zstd-dict",
    "zstd-truncate", "zstd-bit", "any-bit", "arbitrary",
)


def generated(seed: int, number: int) -> tuple[str, bytes, str | None]:
    kind = MUTATIONS[number % len(MUTATIONS)]
    rng = random.Random(f"pack-v1/{seed}/{number}")
    suite = rng.choice((1, 2))
    identity = rng.randbytes(32)
    raw = b"R" + rng.randbytes(rng.randrange(64))
    text = b"Z" + rng.randbytes(rng.randrange(1, 5)) * rng.randrange(1, 100)
    compressed = zstd.compress(text, options={zstd.CompressionParameter.checksum_flag: 1})
    verdict = "REJECT"

    if kind == "arbitrary":
        return kind, rng.randbytes(rng.randrange(512)), None
    if kind == "zstd-checksum":
        compressed = compressed[:-1] + bytes([compressed[-1] ^ 1])
    elif kind == "zstd-second":
        compressed += zstd.compress(b"")
    elif kind == "zstd-dict":
        compressed = compressed[:4] + bytes([compressed[4] | 1, rng.randrange(2)]) + compressed[5:]
    elif kind == "zstd-truncate":
        compressed = compressed[:rng.randrange(len(compressed))]
    elif kind == "zstd-logical":
        text = b"Y" + text[1:]
    elif kind == "zstd-bit":
        encoded = bytearray(compressed)
        encoded[rng.randrange(len(encoded))] ^= 1 << rng.randrange(8)
        compressed = bytes(encoded)
        verdict = None  # padding or the unused bit can still yield a valid image

    items = [(raw, None), (text, compressed), (b"", None)]
    for i in range(rng.randrange(6)):
        content = bytes([i]) + rng.randbytes(rng.randrange(32))
        items.append((content, zstd.compress(content) if rng.getrandbits(1) else None))
    if kind == "raw":
        items = [(data, None) for data, _ in items]
    elif kind == "zstd":
        items = [(data, zstd.compress(data)) for data, _ in items]
    elif kind == "zero":
        items = [(b"", None)]
    elif kind == "equivalent":
        items = [(raw, bytes.fromhex("28b52ffd20") + bytes([len(raw)])
                  + (8 * len(raw) + 1).to_bytes(3, "little") + raw)]
    image = bytearray.fromhex(encode(kind, suite, identity, items)["packHex"])
    count = len(items)
    keys = len(image) - 104 - count * 36
    start = keys - count * 24
    if kind in ("raw", "mixed", "zstd", "zero", "equivalent", "id-change", "optional"):
        verdict = "ACCEPT"
    if kind == "id-change":
        image[16:48] = rng.randbytes(32)
    elif kind == "optional":
        image[-44:-40] = rng.randbytes(4)
    elif kind == "flags":
        image[start + 22 + 24 * rng.randrange(count)] = rng.randrange(1, 256)
    elif kind == "unknown-codec":
        image[start + 20] = rng.randrange(2, 256)
    elif kind == "required":
        struct.pack_into("<I", image, len(image) - 48, 1 | (1 << rng.randrange(1, 32)))
    elif kind == "missing-required":
        image[-48] = 0
    elif kind == "suite":
        image[12] = rng.randrange(3, 256)
    elif kind in ("header", "footer", "trailer"):
        pos = {"header": 0, "footer": -104, "trailer": -40}[kind]
        image[pos:pos + 8] = {"header": b"CSRAWPK0", "footer": b"CSRAWFT0",
                              "trailer": b"CSRAWTR0"}[kind]
    elif kind == "version":
        image[rng.choice((8, -20))] = rng.randrange(2, 256)
    elif kind == "reserved":
        image[rng.choice((15, 48, 63, -18, -1))] = rng.randrange(1, 256)
    elif kind == "bad-count":
        image[-96:-92] = rng.choice((bytes(4), b"\xff" * 4))
    elif kind == "bad-extent":
        image[rng.choice((-88, -80, -72, -64, -56, -32, -24, -16))] ^= 1 << rng.randrange(8)
    elif kind == "overflow":
        image[start:start + 8] = b"\xff" * 8
    elif kind in ("gap", "overlap", "descending"):
        offset = {"gap": 65 + len(raw), "overlap": 63 + len(raw), "descending": 63}[kind]
        struct.pack_into("<Q", image, start + 24, offset)
    elif kind == "past-end":
        image[start + 36:start + 40] = b"\xff" * 4
    elif kind == "raw-length":
        image[start + 8] ^= 1
    elif kind == "raw-expansion":
        image[start + 32:start + 36] = b"\xff" * 4
    elif kind == "ordinal-range":
        struct.pack_into("<I", image, keys + 32, count)
    elif kind == "ordinal-repeat":
        image[keys + 32:keys + 36] = image[keys + 68:keys + 72]
    elif kind == "ordinal-swap":
        image[keys + 32:keys + 36], image[keys + 68:keys + 72] = (
            image[keys + 68:keys + 72], image[keys + 32:keys + 36])
    elif kind == "duplicate-key":
        image[keys:keys + 32] = image[keys + 36:keys + 68]
    elif kind == "key-order":
        image[keys:keys + 72] = image[keys + 36:keys + 72] + image[keys:keys + 36]
    elif kind in ("crc", "logical"):
        image[64 + rng.randrange(len(raw))] ^= 1 << rng.randrange(8)
        if kind == "logical":
            struct.pack_into("<I", image, start + 16, crc(image[64:64 + len(raw)]))
    elif kind == "any-bit":
        image[rng.randrange(len(image))] ^= 1 << rng.randrange(8)
        verdict = None
    reseal(image, count)
    return kind, bytes(image), verdict


def corpus(args, golden):
    for path, group in [(VECTORS, golden)] + [(p, load_examples(p)) for p in args.examples]:
        for case in group:
            name = f"{path.name}/{case['name']}"
            image = bytes.fromhex(case["packHex"])
            yield name, image, case["fullVerify"], case
            if args.all_cuts and case["fullVerify"] == "ACCEPT" and len(image) <= 1024:
                for cut in range(len(image)):
                    yield f"{name}/cut-{cut}", image[:cut], "REJECT", None
                yield f"{name}/trailing", image + b"\x00", "REJECT", None
    for i in range(args.start, args.start + args.cases):
        kind, image, verdict = generated(args.seed, i)
        yield f"seed-{args.seed}/{i}/{kind}", image, verdict, None


def compare(command: list[str], batch: list[tuple[str, bytes, dict]]) -> None:
    queries = "".join(json.dumps({"packHex": image.hex()}) + "\n" for _, image, _ in batch)
    result = subprocess.run(command, input=queries, text=True, capture_output=True, timeout=120)
    lines = result.stdout.splitlines()
    if result.returncode or len(lines) != len(batch):
        case = batch[min(len(lines), len(batch) - 1)]
        raise ValueError(f"Verifier exited {result.returncode}, {len(lines)}/{len(batch)} replies "
                         f"near {case[0]} packHex={case[1].hex()}\n{result.stderr[-2000:]}")
    for (name, image, expected), line in zip(batch, lines, strict=True):
        if json.loads(line) != expected:
            raise ValueError(f"{name} packHex={image.hex()}\nexpected {expected}\nactual {line}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--examples", action="append", default=[], type=Path)
    parser.add_argument("--reproduced", type=Path, help="exact C# reproduction of golden positives")
    parser.add_argument("--cases", type=int, default=500)
    parser.add_argument("--seed", type=int, default=144)
    parser.add_argument("--start", type=int, default=0, help="first zero-based generated case")
    parser.add_argument("--all-cuts", action="store_true", help="every prefix of positive fixtures <=1 KiB")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--oracle-only", action="store_true")
    mode.add_argument("--verifier", nargs=argparse.REMAINDER, help="JSONL verifier command, must be last")
    args = parser.parse_args()
    if min(args.cases, args.start) < 0 or args.verifier == []:
        parser.error("Expected nonnegative cases/start and a command after --verifier")
    golden = load_examples(VECTORS)
    if args.reproduced:
        check_reproduction(args.reproduced, golden)
    digest = hashlib.sha256()
    counts = Counter()
    for inputs in itertools.batched(corpus(args, golden), 512):
        batch = []
        for name, image, verdict, fields in inputs:
            digest.update(len(image).to_bytes(8, "little"))
            digest.update(image)
            try:
                expected = check_case(image, verdict, fields)
            except Exception as error:
                raise ValueError(f"{name} packHex={image.hex()}") from error
            counts[expected["fullVerify"]] += 1
            batch.append((name, image, expected))
        if args.verifier:
            compare(args.verifier, batch)
    print(json.dumps(dict(seed=args.seed, start=args.start, generated=args.cases,
                          allCuts=args.all_cuts, checks=counts, corpusSha256=digest.hexdigest(),
                          crossChecked=counts.total() if args.verifier else 0,
                          python=sys.version.split()[0], zstd=zstd.zstd_version_info)))


if __name__ == "__main__":
    main()
