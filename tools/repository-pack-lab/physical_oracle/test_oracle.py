"""Small unit controls that do not need a .NET build or an existing repository."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from . import _parse
from .packs import Plan, crc32c, mark, read


class OracleTests(unittest.TestCase):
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
