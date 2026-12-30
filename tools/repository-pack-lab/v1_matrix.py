#!/usr/bin/env python3
"""Exercise candidate PackLab interoperability with real codec output and pack sets."""

import argparse
from collections import Counter, defaultdict
from compression import zstd
import hashlib
import io
import json
from pathlib import Path
import random
import subprocess
import tempfile

from v1_differential import check_case, check_reproduction, compare, load_examples
from v1_pack_verifier import export, rebuild, verify
from v1_vectors import encode
from v1_zstd_window import SequenceTables


# Single-segment, FCS, block and maximum window transitions.
LENGTHS = (0, 1, 31, 255, 256, 257, 1023, 1024, 1025, 4096,
           65535, 65536, 65537, 65791, 65792, 131071, 131072, 131073,
           262144, 1048576, 1048577)


def representations(window_log):
    param = zstd.CompressionParameter
    for checksum in (0, 1):
        options = {param.window_log: window_log, param.checksum_flag: checksum}
        for size in LENGTHS:
            raw = (b"abc12345" * ((size + 7) // 8))[:size]
            yield f"check-{checksum}-{size}", raw, zstd.compress(raw, options=options), 0

    # Exercise exact Block_Maximum_Size and empty raw blocks before,
    # between and after independent RLE runs.
    size = min(1 << window_log, 131072)
    raw = b"Q" * (2 * size)
    header = bytes.fromhex("28b52ffd80") + bytes([(window_log - 10) << 3])
    run = ((size << 3) | 2).to_bytes(3, "little") + b"Q"
    blocks = (bytes(3) + run) * 2 + bytes([1, 0, 0])
    yield "rle-limit", raw, header + len(raw).to_bytes(4, "little") + blocks, 0

    # Preserve the library's real blocks and checksum. Explicitly widen an
    # FCS field that a compressor typically emits in two bytes.
    raw = random.Random(144).randbytes(4097)
    frame = zstd.compress(raw, options={param.window_log: window_log, param.checksum_flag: 1})
    pos = 5 if frame[4] & 32 else 6
    width = (int(pos == 5), 2, 4, 8)[frame[4] >> 6]
    wide = frame[:4] + bytes([frame[4] | 0xc0]) + frame[5:pos] + len(raw).to_bytes(8, "little")
    yield "fcs8", raw, wide + frame[pos + width:], 0
    yield "hints", raw, frame, 0x80000001
    if window_log == 10:
        if frame[4] & 32 or frame[5] != 0:
            raise ValueError("Expected the minimum 1024-byte explicit window")
        for mantissa in range(1, 8):
            yield f"mantissa-{mantissa}", raw, frame[:5] + bytes([mantissa]) + frame[6:], 0


def reproduce(command, work, rows, label):
    source = work / "matrix.json"
    destination = work / f"reproduced-{label}.json"
    source.write_text(json.dumps({"cases": rows}), encoding="utf-8")
    subprocess.run(command + ["v1-reproduce", source, destination], check=True,
                   stdout=subprocess.DEVNULL, timeout=120)
    check_reproduction(destination, rows)


def codec_matrix(command: list[str], work: Path) -> dict:
    checked = reproduced = 0
    fingerprint = hashlib.sha256()
    widths = Counter()
    for window in (10, 11, 14, 18, 20):
        rows = []
        batch = []
        for label, raw, stored, hints in representations(window):
            name = f"w{window}-{label}"
            suite = 1 if len(raw) <= 4097 else 2
            row = encode(name, suite, hashlib.sha256(name.encode()).digest(), [(raw, stored)], hints)
            image = bytes.fromhex(row["packHex"])
            result = verify(io.BytesIO(image))
            fingerprint.update(len(image).to_bytes(8, "little"))
            fingerprint.update(image)
            widths[(1, 2, 4, 8)[stored[4] >> 6]] += 1
            rows.append(row)
            batch.append((name, image, result.report()))

        compare(command + ["v1-verify-lines"], batch)
        reproduce(command, work, rows, window)
        checked += len(rows)
        reproduced += sum(row["optionalBits"] == 0 for row in rows)
    if set(widths) != {1, 2, 4, 8}:
        raise ValueError("Incomplete Frame_Content_Size coverage")
    return dict(checked=checked, writerReproductions=reproduced, fcsWidths=widths,
                corpusSha256=fingerprint.hexdigest())


def distance_cases():
    """Generate an exact-window match and a match one byte too far, twice."""
    param = zstd.CompressionParameter
    for distance in (1024, 1025, 1152, 1153):
        prefix = random.Random(144).randbytes(distance)
        raw = prefix + prefix[:1024]
        compressor = zstd.ZstdCompressor(options={
            param.compression_level: 7, param.checksum_flag: 1,
            param.window_log: 10 if distance == 1024 else 11,
        })
        compressor.set_pledged_input_size(len(raw))
        earlier = b"".join(compressor.compress(prefix[i:i + 1024], compressor.FLUSH_BLOCK)
                            for i in range(0, distance, 1024))
        last = compressor.compress(prefix[:1024], compressor.FLUSH_FRAME)
        # Keep the actual compressor output. Require the fixture to exercise
        # the advertised distance instead of accepting an ineffective test.
        if (earlier[4] & 32 or last[0] & 7 != 5
                or SequenceTables().max_distance(memoryview(last)[3:-4], 1024) != distance
                or zstd.decompress(earlier + last) != raw):
            raise ValueError(f"libzstd did not generate the required distance {distance}")
        descriptor = 0 if distance <= 1025 else 1
        declared = earlier[:5] + bytes([descriptor]) + earlier[6:] + last
        label = f"distance-{distance}"
        row = encode(label, 2, hashlib.sha256(label.encode()).digest(), [(raw, declared)])
        yield label, bytes.fromhex(row["packHex"]), "ACCEPT" if distance in (1024, 1152) else "REJECT"


def distance_matrix(command):
    batch = []
    for label, image, verdict in distance_cases():
        batch.append((label, image, check_case(image, verdict)))
    compare(command + ["v1-verify-lines"], batch)
    return {name: result["fullVerify"] for name, _, result in batch}


def reserved_modes(command):
    batch = []
    for descriptor in (0, 8):
        for flag in (1, 2):
            label = f"mode-{descriptor}-{flag}"
            stored = bytearray.fromhex("28b52ffd4000400302200041ea010041450000000154000a000304")
            stored[5] = descriptor
            stored[21] |= flag
            # Recompute the physical checksums around the malformed frame.
            row = encode(label, 2, hashlib.sha256(label.encode()).digest(), [(b"A" * 1088, bytes(stored))])
            image = bytes.fromhex(row["packHex"])
            batch.append((label, image, check_case(image, "REJECT")))
    compare(command + ["v1-verify-lines"], batch)
    return {name: result["fullVerify"] for name, _, result in batch}


def _last_compressed(content):
    return ((len(content) << 3) | 5).to_bytes(3, "little") + content


def fse_frames():
    """Fixed RFC 8878 cases. All expected verdicts are independent of either codec."""
    # An RLE block provides the history. The final sequence copies three
    # bytes. f003 gives [32], e00f gives [31, 1], both at precision 5.
    prefix = bytes.fromhex("28b52ffd200d52000041")
    for label, table, verdict in (("single", "f003", "REJECT"), ("pair", "e00f", "ACCEPT")):
        for field, codes in (("explicit", f"94{table}020080"), ("ll", f"94{table}000020"),
                             ("of", f"6400{table}0020"), ("ml", f"580000{table}20")):
            block = _last_compressed(bytes.fromhex("0001" + codes))
            if field == "explicit":
                yield f"short-{label}", b"A" * 13, prefix + block, verdict
            for descriptor, window in enumerate((1024, 1152)):
                prior = bytes.fromhex(f"28b52ffd40{descriptor:02x}030302200041")
                yield f"{field}-{window}-{label}", b"A" * 1027, prior + block, verdict

    # Probability zero does not count as a symbol. A rare (-1) weight
    # does. Unused bits in the last distribution byte are unconstrained.
    for name, codes, verdict in (
        ("of-leading-zero-single", "640010f8010040", "REJECT"),
        ("of-leading-zero-pair", "640010f0070040", "ACCEPT"),
        ("rare", "94e003020080", "ACCEPT"),
        ("unused", "94e0ff020080", "ACCEPT"),
        ("rle", "5400000001", "ACCEPT"),
        ("repeat-without-table", "fc80", "REJECT"),
        ("no-end-marker", "94e00f020000", "REJECT"),
        ("one-bit-short", "94e00f020040", "REJECT"),
        ("one-bit-extra", "94e00f02000001", "REJECT"),
    ):
        yield name, b"A" * 13, prefix + _last_compressed(bytes.fromhex("0001" + codes)), verdict
    # The intervening compressed block has zero sequences and keeps all
    # three tables, including the RLE tables, for Repeat_Mode.
    repeat = bytes.fromhex("28b52ffd201052000041 440000000194e00f020080 1400000000 2500000001fc80")
    yield "repeat-after-zero", b"A" * 16, repeat, "ACCEPT"

    # One stream of 32 literals, each coded 00. The positive trees have
    # two explicit weights [1, 1] and implied weight 2. In the boundary
    # pair the last FSE symbol is unused but has nonzero probability.
    for name, tree, verdict in (
        ("direct", "8111", "ACCEPT"),
        ("log5", "04103f6304", "ACCEPT"),
        ("log6", "0411fecb12", "ACCEPT"),
        ("log7", "0512fc038140", "REJECT"),
        ("weight11", "05107def6304", "ACCEPT"),
        ("weight12", "06107d3f036304", "REJECT"),
        ("single", "04f0036304", "REJECT"),
        ("short-states", "04103f3102", "REJECT"),
    ):
        literals = bytes.fromhex(tree) + bytes(8) + b"\x01"
        header = ((len(literals) << 14) | (32 << 4) | 2).to_bytes(3, "little")
        block = _last_compressed(header + literals + b"\x00")
        yield f"huffman-{name}", bytes(32), bytes.fromhex("28b52ffd2020") + block, verdict


def fse_matrix(command, work):
    batch = []
    positives = []
    fingerprint = hashlib.sha256()
    for label, raw, stored, verdict in fse_frames():
        name = f"fse-{label}"
        row = encode(name, 2, hashlib.sha256(name.encode()).digest(), [(raw, stored)])
        image = bytes.fromhex(row["packHex"])
        fingerprint.update(len(image).to_bytes(8, "little"))
        fingerprint.update(image)
        if verdict == "ACCEPT":
            positives.append(row)
        batch.append((name, image, check_case(image, verdict, row)))
    compare(command + ["v1-verify-lines"], batch)
    reproduce(command, work, positives, "fse")
    return dict(checked=len(batch), accepted=len(positives), rejected=len(batch) - len(positives),
                writerReproductions=len(positives), corpusSha256=fingerprint.hexdigest())


def check_emitted(command: list[str], work: Path) -> dict:
    manifest = work / "emitted.json"
    subprocess.run(command + ["v1-emit", manifest], check=True, stdout=subprocess.DEVNULL, timeout=120)
    images = []
    paths = []
    payloads = set()
    for i, case in enumerate(load_examples(manifest)):
        path = work / f"{i}.pack"
        path.write_bytes(bytes.fromhex(case["packHex"]))
        paths.append(path)
        output = io.BytesIO()
        with path.open("rb") as stream:
            observed = export(stream, output)
        if case["fullVerify"] != "ACCEPT" or observed.descriptor.digest.hex() != case["sha256OfSuppliedImage"]:
            raise ValueError(f"{path}: emitted descriptor mismatch")
        images.append(observed)
        payloads.add(output.getvalue())

    # The six PackLab fixtures carry the same occurrences in both suites
    # under three different writer policies. Discard the manifest and use
    # only pack files in a different order for recovery.
    manifest.unlink()
    if len(images) != 6 or len(payloads) != 1:
        raise ValueError("Missing or unequal logical exports")
    recovered = rebuild(reversed(paths))
    if recovered != tuple(sorted(images, key=lambda p: p.descriptor.pack_id)):
        raise ValueError("Rebuilt descriptors or physical locations disagree")
    counts = Counter()
    codecs = defaultdict(set)
    for pack in recovered:
        for frame in pack.frames:
            key = (pack.descriptor.suite, frame.chunk_id)
            counts[key] += 1
            codecs[key].add(frame.encoding)
    alternatives = {suite for (suite, _), encodings in codecs.items() if encodings == {0, 1}}
    if alternatives != {1, 2} or len(counts) != 10 or set(counts.values()) != {3}:
        raise ValueError("Missing inter-pack alternatives")
    payload = payloads.pop()
    return dict(packs=len(images), locations=counts.total(), logicalKeys=len(counts),
                rawPerPack=len(payload), rawSha256=hashlib.sha256(payload).hexdigest())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dll", type=Path, help="built ChunkShift.Repository.PackLab.dll")
    command = ["dotnet", str(parser.parse_args().dll)]
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        print(json.dumps(dict(zstd=zstd.zstd_version_info, matrix=codec_matrix(command, work),
                              distances=distance_matrix(command), reserved=reserved_modes(command),
                              fse=fse_matrix(command, work),
                              emitted=check_emitted(command, work))))


if __name__ == "__main__":
    main()
