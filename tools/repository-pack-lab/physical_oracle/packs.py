"""Independent reader for the repo-physical SHA-256, four-byte Raw fixture."""

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from stat import S_ISREG
from struct import Struct, iter_unpack, pack, unpack_from


def require(condition, issue):
    if not condition:
        raise ValueError(issue)


def read(path: Path, limit: int, exact=True):
    """Bounds always come from the fixture profile, never from an image header."""
    st = path.lstat()
    require(S_ISREG(st.st_mode) and 0 < st.st_size <= limit and (not exact or st.st_size == limit),
            f"Unexpected file type or size: {path.name}")
    with path.open("rb") as stream:
        data = stream.read(st.st_size)
        require(len(data) == st.st_size and not stream.read(1), f"Extent changed: {path.name}")
    return data


@dataclass(frozen=True)
class Plan:
    distinct: int
    capacity: int

    def __post_init__(self):
        require(type(self.distinct) is int and 4096 <= self.distinct <= 100_000_000, "Distinct limit")
        require(type(self.capacity) is int and 1024 <= self.capacity <= 65536, "Capacity limit")
        require(self.count <= 4096, "Pack count limit")

    @property
    def addition(self):
        return min(1024, self.distinct // 8, self.capacity - 1)

    @property
    def base(self):
        return self.distinct - 2 * self.addition

    @property
    def count(self):
        return (self.base + self.capacity - 1) // self.capacity + 2

    @property
    def rows(self):
        return min(500_000, max(4096, self.distinct // 4))

    @property
    def pack_bytes(self):
        return 168 * self.count + 64 * (self.distinct + 1)

    def slot_limit(self, sequence):
        require(1 <= sequence <= 5, "Generation outside the fixture")
        if sequence == 5:
            # A dense rebuild can cut one row early at the duplicate zero.
            return 1 + self.distinct // (self.rows - 1)
        # G1 has no copies. Each append adds a single delta. Compaction
        # keeps unaffected G1 ranges and merges at most two windows. Even
        # both deltas and one early cut fit in one extra slot per window.
        base_slots = (self.base + self.rows - 1) // self.rows
        return base_slots + min(sequence - 1, 2)

    def bounds(self):
        per_segment = 96 + 76 * self.count
        # The base and its two deltas are read once across the first three generations.
        slots = sum(self.slot_limit(seq) for seq in (3, 4, 5))
        images = 3 * 62 * (self.distinct + 1) + slots * per_segment
        return dict(distinct=self.distinct, framesPerPack=self.capacity, packs=self.count,
                    locations=self.distinct + 1, packBytes=self.pack_bytes, maxSegmentLocations=self.rows,
                    maxPackBytes=168 + 64 * self.capacity, maxSegmentBytes=62 * self.rows + per_segment,
                    bitmapBytes=(self.distinct + 8) // 8, segmentReadUpperBytes=images, scratchBytes=0)

    def shapes(self):
        start = 0
        for i in range(self.count):
            count = min(self.capacity, self.base - start) if start < self.base else self.addition
            identity = sha256(f"scale-v1/physical-{self.distinct}-{self.capacity}/{i}".encode("ascii")).digest()
            yield identity, start, count, count + (i == self.count - 1)
            start += count


@dataclass(frozen=True, slots=True)
class Block:
    identity: bytes
    digest: bytes
    start: int
    count: int
    frames: int

    @property
    def descriptor(self):
        return self.identity, self.digest, 168 + 64 * self.frames, self.frames


def mark(bitmap, number):
    byte = number >> 3
    mask = 1 << (number & 7)
    if bitmap[byte] & mask:
        raise ValueError("Repeated physical coordinate")
    bitmap[byte] |= mask


# Reflected Castagnoli. Advance four little-endian bytes per step. A separate
# byte path handles the end of arbitrary inputs such as the standard check.
def _byte(value):
    for _ in range(8):
        value = (value >> 1) ^ (0x82F63B78 if value & 1 else 0)
    return value


_T0 = tuple(map(_byte, range(256)))
_T1 = tuple(map(_byte, _T0))
_T2 = tuple(map(_byte, _T1))
_T3 = tuple(map(_byte, _T2))


def crc_word(value):
    return _T3[value & 255] ^ _T2[(value >> 8) & 255] ^ _T1[(value >> 16) & 255] ^ _T0[value >> 24]


def crc32c(*parts):
    crc = 0xFFFFFFFF
    for part in parts:
        stop = len(part) & ~3
        for (word,) in iter_unpack("<I", part[:stop]):
            crc = crc_word(crc ^ word)
        for byte in part[stop:]:
            crc = _T0[(crc ^ byte) & 255] ^ (crc >> 8)
    return crc ^ 0xFFFFFFFF


FIXED24 = Struct("<QIIIHH")


def check_pack(raw, identity, start, count, frames, logical):
    """Require the canonical output of this fixture, including zero optional bits."""
    size = 168 + 64 * frames
    directory = 64 + 4 * frames
    hashes = directory + 24 * frames
    footer = size - 104
    image = memoryview(raw)
    require(len(image) == size and image[:64] == pack("<8sHHHH32s16x", b"CSHPACK1", 1, 64, 2, 0, identity),
            "Pack header")
    require(image[-40:] == pack("<8sQIHHQI4x", b"CSHPKTR1", footer, 64, 1, 0, size, crc32c(image[-104:-8])),
            "Pack trailer")
    meta = crc32c(image[:64], image[directory:footer])
    require(image[footer:-40] == pack("<8sIIQQQQQII", b"CSHPKFT1", frames, meta, 4 * frames,
                                     directory, 24 * frames, hashes, 36 * frames, 0, 0), "Pack footer")
    for ordinal, (value,) in enumerate(iter_unpack("<I", image[64:directory])):
        require(value == (0 if ordinal == count else start + ordinal), "Unexpected logical body")
        expected = 64 + 4 * ordinal, 4, 4, crc_word(0xFFFFFFFF ^ value) ^ 0xFFFFFFFF, 0, 0
        require(FIXED24.unpack_from(image, directory + 24 * ordinal) == expected, "Fixed24 row")
    logical.update(image[64:64 + 4 * count])
    seen = bytearray((frames + 7) // 8)
    previous = b""
    for key, ordinal in iter_unpack("<32sI", image[hashes:footer]):
        require(key > previous and ordinal < frames, "HashIndex order or ordinal")
        mark(seen, ordinal)
        offset = 64 + 4 * ordinal
        require(key == sha256(image[offset:offset + 4]).digest(), "HashIndex key")
        previous = key
    return Block(identity, sha256(image).digest(), start, count, frames)


def verify_packs(directory, plan):
    require(crc32c(b"123456789") == 0xE3069283, "CRC32C self-check")
    logical = sha256()
    blocks = []
    for identity, start, count, frames in plan.shapes():
        path = directory / (identity.hex() + ".pack")
        blocks.append(check_pack(read(path, 168 + 64 * frames), identity, start, count, frames, logical))
    require(len({block.identity for block in blocks}) == plan.count, "Repeated PackId")
    return blocks, logical.hexdigest()
