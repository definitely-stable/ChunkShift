"""Small unit controls that do not need a .NET build or an existing repository."""

from hashlib import sha256
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
import unittest

from . import _parse
from .index import Head, catalog
from .packs import Plan, crc32c, mark, read


class OracleTests(unittest.TestCase):
    def test_compaction_retains_an_unaffected_stable_tail(self):
        # 4,097 G1 keys. Neither delta intersects the last one. G4 emits
        # two merged slots plus that singleton. G5 needs only two slots.
        plan = Plan(5461, 1024)
        keys = [sha256(pack("<I", i)).digest() for i in range(plan.distinct)]
        ordered = sorted(keys)
        self.assertEqual(plan.base, 4097)
        self.assertGreater(max(keys[:plan.base]), max(keys[plan.base:] + keys[:1]))
        self.assertIn(keys[0], ordered[4096:-1])
        parent = sha256(b"G3").digest()
        body = pack("<8sHHH2xI12x32s", b"CSIGEN01", 1, 64, 1, 3, parent)
        for start, count, copies, packs in ((0, 4096, 0, 7), (4096, 1364, 1, 6), (5460, 1, 0, 1)):
            body += pack("<HHIII32s32s32s", 1, 2, count, copies, packs, ordered[start],
                         ordered[start + count - 1], sha256(ordered[start]).digest())
        head = Head(bytes(32), bytes(32), sha256(body).digest(), bytes(32))
        with TemporaryDirectory() as temp:
            root = Path(temp)
            namespace = root / ("idx-" + head.space.hex())
            namespace.mkdir()
            path = namespace / (head.catalog.hex() + ".gic")
            path.write_bytes(body + head.catalog)
            _, slots = catalog(root, head, parent, plan, 4, plan.count, plan.distinct + 1)
            self.assertEqual([4096, 1364, 1], [s.keys for s in slots])
            with self.assertRaisesRegex(ValueError, "file type or size"):
                catalog(root, head, None, plan, 5, plan.count, plan.distinct + 1)
            path.write_bytes(bytes(96 + 112 * 5))
            with self.assertRaisesRegex(ValueError, "file type or size"):
                catalog(root, head, parent, plan, 4, plan.count, plan.distinct + 1)
        # Independently charge the three passes for at most 4 + 4 + 2 slots.
        upper = 3 * 62 * 5462 + 10 * (96 + 76 * 7)
        self.assertEqual(upper, plan.bounds()["segmentReadUpperBytes"])

    def test_capacity_and_bounds(self):
        for n, cap in ((4095, 2000), (4096, 1023), (10_000_000, 1024), (100_000_001, 50_000),
                       (4096, 65537), (4096.0, 2048), (4096, True)):
            with self.subTest(n=n, capacity=cap), self.assertRaises(ValueError):
                Plan(n, cap)
        for n, cap, packs, bitmap in ((4096, 1024, 5, 513), (8192, 1024, 9, 1025),
                                     (10_000_000, 50_000, 202, 1_250_001),
                                     (100_000_000, 50_000, 2002, 12_500_001)):
            plan = Plan(n, cap)
            self.assertEqual(packs, plan.count)
            self.assertEqual(bitmap, plan.bounds()["bitmapBytes"])
            offset = 0
            for i, (_, start, count, frames) in enumerate(plan.shapes()):
                self.assertEqual(offset, start)
                self.assertLessEqual(frames, cap)
                self.assertEqual(int(i == packs - 1), frames - count)
                offset += count
            self.assertEqual(n, offset)

    def test_crc32c_unaligned_domains(self):
        data = bytes(range(256)) + b"abc"
        crc = 0xFFFFFFFF
        for byte in data:
            crc ^= byte
            for _ in range(8):
                crc = (crc >> 1) ^ (0x82F63B78 if crc & 1 else 0)
        for cut in range(10):
            self.assertEqual(crc ^ 0xFFFFFFFF, crc32c(data[:cut], data[cut:]))
        self.assertEqual(0xE3069283, crc32c(b"123456789"))

    def test_duplicate_coordinate_rejected(self):
        bits = bytearray(2)
        for i in [8, 7, 0]:
            mark(bits, i)
        self.assertEqual(b"\x81\x01", bits)
        with self.assertRaises(ValueError):
            mark(bits, 7)

    def test_bounded_input(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "record"
            path.write_bytes(b"12345")
            self.assertEqual(b"12345", read(path, 5))
            for limit in [4, 6]:
                with self.assertRaises(ValueError):
                    read(path, limit)
            with self.assertRaises(ValueError):
                read(path, 4, exact=False)
        with self.assertRaises(ValueError):
            _parse(b'{"sha256":"one","sha256":"another"}')
