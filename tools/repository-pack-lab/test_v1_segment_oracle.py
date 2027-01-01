"""Small independent GlobalIndex v1 images. No C# encoder or external fixture files."""

from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import struct
import tempfile
import unittest

import v1_segment_oracle as oracle
from v1_vectors import encode


def seal(body):
    return body + sha256(body).digest()


def edit(image, offset, value):
    body = bytearray(image[:-32])
    body[offset:offset + len(value)] = value
    return seal(bytes(body))


def catalog(entries, parent=None):
    rows = (struct.pack("<HHIII32s32s32s", e.level, e.suite, e.keys, e.copies, e.packs,
                        e.first, e.last, e.digest) for e in entries)
    return seal(struct.pack("<8sHHH2xI12x32s", b"CSIGEN01", 1, 64, int(parent is not None),
                            len(entries), parent or bytes(32)) + b"".join(rows))


def segment(suite, packs, selected=None):
    rows, table = {}, bytearray()
    for number, pack in enumerate(packs):
        physical = bytes.fromhex(pack["packHex"])
        table += struct.pack("<32s32sQI", physical[16:48], sha256(physical).digest(),
                             len(physical), len(pack["frames"]))
        for f in pack["frames"]:
            key = bytes.fromhex(f["chunkId"])
            if selected is None or key in selected:
                rows.setdefault(key, []).append((number, f["ordinal"], f["offset"],
                                                 len(f["rawHex"]) // 2, len(f["storedHex"]) // 2,
                                                 int(f["crc32c"], 16), f["encoding"]))
    keys = sorted(rows)
    copies = [(i, location) for i, key in enumerate(keys) for location in rows[key][1:]]
    locations = [rows[key][0] for key in keys] + [location for _, location in copies]
    body = struct.pack("<8sHHH2xIII36x", b"CSGIDX01", 1, 64, suite, len(keys), len(copies), len(packs))
    body += b"".join(keys) + b"".join(struct.pack("<I", i) for i, _ in copies)
    for fmt, column in zip("IIQIIIH", zip(*locations, strict=True), strict=True):
        body += struct.pack(f"<{len(column)}{fmt}", *column)
    data = seal(body + table)
    return oracle.Entry(1, suite, len(keys), len(copies), len(packs), keys[0], keys[-1], data[-32:]), data


class SegmentOracleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        empty = bytes.fromhex("28b52ffd2000010000")
        abc = bytes.fromhex("28b52ffd2003190000616263")
        cls.a = encode("raw", 2, bytes(32), [(b"", None), (b"abc", None)])
        cls.b = encode("zstd", 2, b"B" * 32, [(b"abc", abc), (b"", empty)])
        cls.blake = encode("blake", 1, b"C" * 32, [(b"abc", None)])
        cls.ref, cls.data = segment(2, [cls.a, cls.b])
        cls.generation = catalog([cls.ref])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.paths = [self.root / f"{i}.pack" for i in range(3)]
        for path, obj in zip(self.paths, (self.a, self.b, self.blake), strict=True):
            path.write_bytes(bytes.fromhex(obj["packHex"]))

    def store(self, ext, data):
        file = self.root / (data[-32:].hex() + ext)
        file.write_bytes(data)
        return file

    def test_exact_images_and_alternate_positions(self):
        # Keys abc and empty. The primary pack has ordinals 1 and 0, sharing
        # an offset. In the alternate they have distinct offsets and ordinals 0 and 1.
        self.assertEqual(self.data[-32:].hex(), "669a79f6e821783e80ae82f7608970dac77bf89b4a20d1098f8d38858f5858ad")
        self.assertEqual(self.generation[-32:].hex(), "865d711247b8fb82367580dff1a8e6590c2d7a0cff5f05946ce23eacb0e00bd9")
        oracle.check_segment(self.data, self.ref)
        self.store(".gix", self.data)
        path = self.store(".gic", self.generation)
        self.assertEqual(oracle.compare(path, self.paths[1::-1]),
                         dict(catalogSha256=path.stem, packs=2, segments=1, locations=4, rows=4))

    def test_overlapping_delta_and_two_suites(self):
        delta, data = segment(2, [self.a])
        blake, other = segment(1, [self.blake])
        for image in (self.data, data, other):
            self.store(".gix", image)
        image = catalog([replace(delta, level=0), blake, self.ref], self.generation[-32:])
        parent, _ = oracle.read_catalog(image, image[-32:])
        self.assertEqual(parent, self.generation[-32:])
        result = oracle.compare(self.store(".gic", image), self.paths)
        self.assertEqual((result["segments"], result["locations"], result["rows"]), (3, 5, 7))

    def test_nonoverlapping_split_and_missing_rows(self):
        entries = []
        for key in (self.ref.first, self.ref.last):
            ref, data = segment(2, [self.a, self.b], {key})
            self.store(".gix", data)
            entries.append(ref)
        self.assertEqual(oracle.compare(self.store(".gic", catalog(entries)), self.paths[:2])["locations"], 4)
        with self.assertRaisesRegex(oracle.InvalidIndex, "Missing retained"):
            oracle.compare(self.store(".gic", catalog(entries[:1])), self.paths[:2])

    def test_three_copies_and_external_pin(self):
        third = encode("extra", 2, b"D" * 32, [(b"abc", None)])
        ref, segment_bytes = segment(2, [self.a, self.b, third])
        self.assertEqual(ref.copies, 3)
        oracle.check_segment(segment_bytes, ref)
        with self.assertRaisesRegex(oracle.InvalidIndex, "pin"):
            oracle.check_segment(segment_bytes, replace(ref, digest=self.ref.digest))
        with self.assertRaisesRegex(oracle.InvalidIndex, "pin"):
            oracle.read_catalog(catalog([ref]), self.generation[-32:])

    def test_missing_and_resealed_wrong_physical_row(self):
        path = self.store(".gic", self.generation)
        with self.assertRaises(FileNotFoundError):
            oracle.compare(path, self.paths[:2])
        for offset in (232, 288):  # CRC32C and PackDigest
            image = edit(self.data, offset, bytes([self.data[offset] ^ 1]))
            ref = replace(self.ref, digest=image[-32:])
            oracle.check_segment(image, ref)
            self.store(".gix", image)
            with self.assertRaisesRegex(oracle.InvalidIndex, "mismatch"):
                oracle.compare(self.store(".gic", catalog([ref])), self.paths[:2])

    def test_resealed_malformed_columns_and_table(self):
        for offset, raw in (
            (0, b"!"), (8, b"\x02"), (10, b"!"), (12, b"\x03"), (14, b"!"), (28, b"!"),
            (16, b"\xff" * 4), (20, b"\xff" * 4), (24, b"\x00"), (96, self.ref.first),
            (128, b"\x02"), (128, struct.pack("<II", 1, 0)), (136, b"\x01"), (144, b"\x02"),
            (152, b"\x00"), (156, b"\x02"), (168, b"\xff" * 8), (184, b"\x41"),
            (200, b"\x04"), (208, b"\x04"), (224, b"\x0b"), (224, b"\x00"),
            (228, b"\x08"), (248, b"\x03"), (320, b"\xff" * 8),
            (328, b"\xff" * 4), (332, bytes(32)),
        ):
            image = edit(self.data, offset, raw)
            with self.subTest(offset=offset), self.assertRaises(oracle.InvalidIndex):
                oracle.check_segment(image, replace(self.ref, digest=image[-32:]))

    def test_invalid_generation_order_or_metadata(self):
        different = replace(self.ref, digest=b"X" * 32)
        for entries in ([self.ref, self.ref], [self.ref, different], [self.ref, replace(different, level=0)],
                        [replace(self.ref, suite=3)], [replace(self.ref, first=self.ref.last)],
                        [replace(self.ref, keys=0)], [replace(self.ref, packs=0xffffffff)]):
            image = catalog(entries)
            with self.assertRaises(oracle.InvalidIndex):
                oracle.read_catalog(image, image[-32:])
        for offset in (0, 8, 10, 12, 14, 16, 20, 32):
            image = edit(self.generation, offset, b"\xff")
            with self.assertRaises(oracle.InvalidIndex):
                oracle.read_catalog(image, image[-32:])

    def test_length_pins_and_limits(self):
        for image, parse in ((self.data, lambda b: oracle.check_segment(b, self.ref)),
                             (self.generation, lambda b: oracle.read_catalog(b, self.generation[-32:]))):
            for cut in range(len(image)):
                with self.assertRaises(oracle.InvalidIndex):
                    parse(image[:cut])
            for bad in (image + b"!", image[:-32] + bytes(32), edit(image, 0, b"!")):
                with self.assertRaises(oracle.InvalidIndex):
                    parse(bad)
        for field in ("catalog_bytes", "segments", "segment_bytes", "locations", "descriptors",
                      "total_bytes", "total_rows"):
            with self.subTest(field=field), self.assertRaises(oracle.InvalidIndex):
                oracle.read_catalog(self.generation, self.generation[-32:], oracle.Limits(**{field: 0}))
        self.assertEqual(oracle.compare(self.store(".gic", catalog([])), [])["rows"], 0)
