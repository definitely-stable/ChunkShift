#!/usr/bin/env python3
"""Independent Pack v1 Fixed24 decoder. Requires CPython 3.14 with compression.zstd."""

import argparse
from compression import zstd
from dataclasses import dataclass, fields, replace
import hashlib
import json
from pathlib import Path
import struct
import sys
import tempfile
from typing import BinaryIO, Iterable

from v1_zstd_window import SequenceError, SequenceTables

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "csm-fixtures"))
from blake3_reference import blake3

MIB = 1 << 20
HASH = {1: blake3, 2: hashlib.sha256}


class InvalidPack(ValueError):
    """The bytes cannot be accepted under this v1 profile."""


class Unsupported(InvalidPack):
    """An unknown version, feature, suite or encoding is required."""


class LimitExceeded(InvalidPack):
    """The caller's work or memory policy ruled out this candidate."""


class Mismatch(InvalidPack):
    """The verified pack differs from the external expectation."""


def _validate_limits(limits) -> None:
    for field in fields(limits):
        value = getattr(limits, field.name)
        if type(value) is not int or value < 0:
            raise ValueError(f"{field.name} must be a nonnegative integer")


@dataclass(frozen=True, slots=True)
class Limits:
    # Operational ceilings, independent of the widths on the wire.
    physical: int = 256 * MIB
    count: int = 65536
    index: int = 8 * MIB
    stored: int = 16 * MIB
    raw: int = 16 * MIB
    decoded: int = 512 * MIB
    window: int = MIB
    scratch: int = 32 * MIB

    def __post_init__(self):
        _validate_limits(self)


@dataclass(frozen=True, slots=True)
class Frame:
    ordinal: int
    chunk_id: bytes
    offset: int
    raw: int
    stored: int
    crc: int
    encoding: int

    def report(self) -> dict:
        return dict(ordinal=self.ordinal, chunkId=self.chunk_id.hex(), offset=self.offset,
                    rawLength=self.raw, storedLength=self.stored, encoding=self.encoding,
                    crc32c=f"{self.crc:08x}")


@dataclass(frozen=True, slots=True)
class Descriptor:
    suite: int
    pack_id: bytes
    digest: bytes
    physical: int
    count: int


@dataclass(frozen=True, slots=True)
class Verified:
    descriptor: Descriptor
    frames: tuple[Frame, ...]
    matched_expected_descriptor: bool

    def report(self) -> dict:
        d = self.descriptor
        return dict(fullVerify="ACCEPT", packId=d.pack_id.hex(), suiteCode=d.suite,
                    packDigest=d.digest.hex(), physicalBytes=d.physical,
                    frames=[f.report() for f in self.frames])


def _entry(value: int) -> int:
    for _ in range(8):
        value = (value >> 1) ^ (0x82f63b78 if value & 1 else 0)
    return value


_TABLE = tuple(map(_entry, range(256)))


def crc32c(*parts) -> int:
    state = 0xffffffff
    for part in parts:
        for byte in part:
            state = _TABLE[(state ^ byte) & 255] ^ (state >> 8)
    return state ^ 0xffffffff


def _read(source: BinaryIO, buffer: memoryview) -> None:
    while buffer:
        request = min(len(buffer), 65536)
        block = source.read(request)
        if not block or len(block) > request:
            raise InvalidPack("Unexpected EOF or invalid read count")
        buffer[:len(block)] = block
        buffer = buffer[len(block):]


def _at(source: BinaryIO, offset: int, size: int) -> bytearray:
    if source.seek(offset) != offset:
        raise OSError("Seek failed")
    data = bytearray(size)
    _read(source, memoryview(data))
    return data


def _geometry(tail: bytearray, physical: int, limits: Limits) -> tuple[int, int, int, int]:
    if tail[:8] != b"CSHPKFT1" or tail[64:72] != b"CSHPKTR1":
        raise InvalidPack("Footer or trailer magic")
    footer, size, version, zero, length, check, reserved = struct.unpack_from("<QIHHQII", tail, 72)
    if crc32c(tail[:96]) != check:
        raise InvalidPack("Tail CRC32C")
    if version != 1:
        raise Unsupported("Trailer version")
    if footer != physical - 104 or size != 64 or length != physical or zero or reserved:
        raise InvalidPack("Trailer fields")
    count, meta, payload, directory, width, keys, key_bytes, required, _optional = (
        struct.unpack_from("<IIQQQQQII", tail, 8))
    if required & ~1:
        raise Unsupported("Required feature")
    if not count or count * 60 > physical - 168:
        raise InvalidPack("No frames or impossible index size")
    if count > limits.count or count * 60 > limits.index:
        raise LimitExceeded("Frame count or index budget")
    # Derive from the actual EOF backwards. Never seek using an unchecked field.
    hashes = physical - 104 - count * 36
    start = hashes - count * 24
    if (payload, directory, width, keys, key_bytes) != (
            start - 64, start, 24 * count, hashes, 36 * count):
        raise InvalidPack("Section geometry")
    if payload > count * 0xffffffff:
        raise InvalidPack("Payload exceeds total representable stored lengths")
    if payload > count * limits.stored:
        raise LimitExceeded("Aggregate stored lengths")
    return count, start, meta, required


def _parse_index(index: bytearray, count: int, end: int, required: int,
                 limits: Limits) -> tuple[Frame, ...]:
    # The lookup permutation doubles as an initialized/absent check.
    by_ordinal = [None] * count
    previous = b""
    for key, ordinal in struct.iter_unpack("<32sI", memoryview(index)[24 * count:]):
        if key <= previous:
            raise InvalidPack("Non-increasing ChunkId")
        previous = key
        if ordinal >= count or by_ordinal[ordinal] is not None:
            raise InvalidPack("Non-bijective ordinal")
        offset, raw, stored, crc, codec, flags = struct.unpack_from("<QIIIHH", index, 24 * ordinal)
        if codec not in (0, 1) or flags:
            raise Unsupported("Encoding or flags")
        if (codec == 0 and raw != stored) or (codec == 1 and not stored):
            raise InvalidPack("Frame lengths")
        if raw > limits.raw or stored > limits.stored:
            raise LimitExceeded("Frame budget")
        by_ordinal[ordinal] = Frame(ordinal, key, offset, raw, stored, crc, codec)

    cursor = 64
    decoded = codecs = 0
    for frame in by_ordinal:  # exactly count unique ordinals in [0, count)
        if frame.offset != cursor or frame.stored > end - cursor:
            raise InvalidPack("Frame outside contiguous payload")
        cursor += frame.stored
        decoded += frame.raw
        codecs |= frame.encoding
    if cursor != end or codecs != required:
        raise InvalidPack("Incomplete payload coverage or inconsistent feature mask")
    if decoded > limits.decoded:
        raise LimitExceeded("Decoded byte budget")
    return tuple(by_ordinal)


def _zstd(data: memoryview, output: memoryview, window_cap: int) -> None:
    raw = len(output)
    if len(data) < 6 or data[:4] != b"\x28\xb5\x2f\xfd":
        raise InvalidPack("Expected a standard Zstandard frame")
    flags = data[4]
    # The unused bit 4 is ignored. Reject reserved bit 3 and even an
    # explicitly encoded Dictionary_ID=0. No dictionary is ever provided.
    if flags & 0x0b:
        raise InvalidPack("Zstandard reserved bit or dictionary field")
    single = bool(flags & 0x20)
    width = (int(single), 2, 4, 8)[flags >> 6]
    pos = 5 if single else 6
    if not width or len(data) < pos + width:
        raise InvalidPack("Missing or short Frame_Content_Size")
    fcs = int.from_bytes(data[pos:pos + width], "little") + (256 if width == 2 else 0)
    if fcs != raw:
        raise InvalidPack("Frame_Content_Size mismatch")
    if single:
        window = fcs
    else:
        exponent, mantissa = divmod(data[5], 8)
        window = (8 + mantissa) << (7 + exponent)
    if window > MIB:
        raise InvalidPack("Zstandard window above 1 MiB")

    if window > window_cap:
        raise LimitExceeded("Zstandard window budget")

    # Limit each block separately. Bounding total output alone can miss an
    # oversized compressed block when Window_Size < Frame_Content_Size.
    maximum = min(window, 131072)
    tables = SequenceTables()
    decoder = zstd.ZstdDecompressor(options={zstd.DecompressionParameter.window_log_max: 20})
    pos += width
    consumed = written = 0
    while True:
        if len(data) - pos < 3:
            raise InvalidPack("Short Zstandard block header")
        header = int.from_bytes(data[pos:pos + 3], "little")
        pos += 3
        last, kind, size = bool(header & 1), (header >> 1) & 3, header >> 3
        content = 1 if kind == 1 else size
        if kind == 3 or max(size, content) > maximum:
            raise InvalidPack("Invalid Zstandard block type or size")
        block_start = pos
        pos += content
        if last and flags & 4:
            pos += 4  # libzstd verifies the checksum on this final call
        if pos > len(data) or (last and pos != len(data)):
            raise InvalidPack("Zstandard truncation or suffix")
        cap = min(maximum, raw - written)
        try:
            block = decoder.decompress(data[consumed:pos], max_length=cap + 1)
        except zstd.ZstdError as error:
            raise InvalidPack("Zstandard decode failed") from error
        if len(block) > cap or decoder.eof != last or decoder.unused_data:
            raise InvalidPack("Zstandard block length or frame boundary")
        if not last and not decoder.needs_input:
            raise InvalidPack("Unconsumed Zstandard block")
        if kind == 2:
            compressed = data[block_start:block_start + content]
            try:
                # FSE distributions and exact bit consumption apply even
                # when the entire frame fits inside the declared window.
                if tables.max_distance(compressed, len(block)) > window:
                    raise InvalidPack("Zstandard match beyond declared window")
            except SequenceError as error:
                raise InvalidPack("Invalid Zstandard compressed block metadata") from error
        output[written:written + len(block)] = block
        written += len(block)
        consumed = pos
        if last:
            break
    if written != raw:
        raise InvalidPack("Zstandard output length")


def _verify(source: BinaryIO, limits: Limits, expected: Descriptor | None,
            private_output: BinaryIO | None) -> Verified:
    physical = source.seek(0, 2)
    if physical < 228:
        raise InvalidPack("Short pack")
    if physical > limits.physical:
        raise LimitExceeded("Physical byte budget")
    tail = _at(source, physical - 104, 104)
    count, start, metadata_crc, required = _geometry(tail, physical, limits)
    header = _at(source, 0, 64)
    magic, version, size, suite, reserved, pack_id, zero = struct.unpack("<8sHHHH32s16s", header)
    if magic != b"CSHPACK1" or size != 64 or reserved or any(zero):
        raise InvalidPack("Header")
    if version != 1 or suite not in HASH:
        raise Unsupported("Header version or HashSuite")
    index = _at(source, start, count * 60)
    if crc32c(header, index) != metadata_crc:
        raise InvalidPack("Metadata CRC32C")
    frames = _parse_index(index, count, start, required, limits)

    digest = hashlib.sha256(header)
    stored_size = max(f.stored for f in frames)
    output_size = max((f.raw for f in frames if f.encoding), default=0)
    if stored_size + output_size > limits.scratch:
        raise LimitExceeded("Frame scratch budget")
    scratch = memoryview(bytearray(stored_size))
    output = memoryview(bytearray(output_size))
    if source.seek(64) != 64:
        raise OSError("Seek failed")
    for frame in frames:
        stored = scratch[:frame.stored]
        _read(source, stored)
        if crc32c(stored) != frame.crc:
            raise InvalidPack(f"Frame {frame.ordinal} CRC32C")
        digest.update(stored)
        raw = stored
        if frame.encoding:
            raw = output[:frame.raw]
            _zstd(stored, raw, limits.window)
        if HASH[suite](raw).digest() != frame.chunk_id:
            raise InvalidPack(f"Frame {frame.ordinal} ChunkId")
        if private_output is not None:
            if private_output.write(raw) != len(raw):
                raise OSError("Short private export write")
    digest.update(index)
    digest.update(tail)
    if source.seek(0, 2) != physical:
        raise InvalidPack("Source changed length")
    descriptor = Descriptor(suite, pack_id, digest.digest(), physical, count)
    if expected is not None and descriptor != expected:
        raise Mismatch("External descriptor mismatch")
    return Verified(descriptor, frames, expected is not None)


def verify(source: BinaryIO, limits: Limits = Limits(), expected: Descriptor | None = None) -> Verified:
    """Verify one stable seekable source. No claim about subsequent reads or catalog membership."""
    return _verify(source, limits, expected, None)


def export(source: BinaryIO, target: BinaryIO, limits: Limits = Limits(),
           expected: Descriptor | None = None) -> Verified:
    """Emit raw bytes in physical order only after all checks, including the final digest."""
    with tempfile.TemporaryFile() as staging:
        verified = _verify(source, limits, expected, staging)
        staging.seek(0)
        while block := staging.read(65536):
            if target.write(block) != len(block):
                raise OSError("Short export write")
        return verified


@dataclass(frozen=True, slots=True)
class RebuildLimits:
    packs: int = 256
    physical: int = 4096 * MIB
    index: int = 16 * MIB
    locations: int = 262144
    decoded: int = 4096 * MIB

    def __post_init__(self):
        _validate_limits(self)


def rebuild(paths: Iterable[Path], limits: Limits = Limits(),
            total: RebuildLimits = RebuildLimits()) -> tuple[Verified, ...]:
    """Recover every location of an explicit candidate set, without picking active packs."""
    packs = {}
    lengths = {}
    physical = index = locations = decoded = 0
    for path in paths:
        if len(packs) >= total.packs:
            raise LimitExceeded("Pack count")
        remaining = replace(limits, physical=min(limits.physical, total.physical - physical),
                            index=min(limits.index, total.index - index),
                            count=min(limits.count, total.locations - locations),
                            decoded=min(limits.decoded, total.decoded - decoded))
        with path.open("rb") as source:
            pack = verify(source, remaining)
        d = pack.descriptor
        if d.pack_id in packs:
            raise InvalidPack("Duplicate PackId")
        packs[d.pack_id] = pack
        physical += d.physical
        locations += d.count
        index += 60 * d.count
        for frame in pack.frames:
            key = (d.suite, frame.chunk_id)
            if lengths.setdefault(key, frame.raw) != frame.raw:
                raise InvalidPack("Conflicting logical lengths")
            decoded += frame.raw
    return tuple(packs[identity] for identity in sorted(packs))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("verify", "export"):
        sub.add_parser(name).add_argument("path", type=Path)
    sub.add_parser("rebuild").add_argument("paths", type=Path, nargs="+")
    args = parser.parse_args()
    try:
        if args.command == "rebuild":
            result = rebuild(args.paths)
            json.dump({"candidates": [pack.report() for pack in result]}, sys.stdout)
        else:
            with args.path.open("rb") as source:
                if args.command == "export":
                    export(source, sys.stdout.buffer)
                    return
                json.dump(verify(source).report(), sys.stdout)
        print()
    except (OSError, InvalidPack) as error:
        parser.exit(1, f"{type(error).__name__}: {error}\n")


if __name__ == "__main__":
    main()
