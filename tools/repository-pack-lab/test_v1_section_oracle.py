"""Tiny E2 fixtures built from independent Pack v1, GIC and GIX encoders."""

from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import struct
import tempfile
import unittest

from test_v1_segment_oracle import catalog, edit, segment
import v1_section_oracle as e2
from v1_segment_oracle import InvalidIndex
from v1_vectors import encode


def image(parts, parent=None, *, extra=b""):
    gic = catalog([entry for entry, _ in parts], parent)
    body = gic + b"".join(section for _, section in parts) + extra
    header = b"CSGE2D01" + struct.pack("<HHI", 1, 64, 0)
    header += struct.pack("<QQ", len(gic), len(body) + 64) + gic[-32:]
    return header + body


class SectionOracleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        a = encode("raw", 2, b"A" * 32, [(b"", None), (b"abc", None)])
        b = encode("zstd", 2, b"B" * 32, [(b"abc", bytes.fromhex("28b52ffd2003190000616263")),
                                          (b"", bytes.fromhex("28b52ffd2000010000"))])
        keys = sorted(bytes.fromhex(f["chunkId"]) for f in a["frames"])
        cls.parts = [segment(2, [a, b], {k}) for k in keys]
        cls.whole = segment(2, [a, b])
        cls.blake = segment(1, [encode("blake", 1, b"C" * 32, [(b"abc", None)])])
        cls.valid = image(cls.parts, parent=sha256(b"previous").digest())

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def store(self, data):
        path = self.root / (sha256(data[:64]).hexdigest() + ".e2")
        path.write_bytes(data)
        return path

    def reject(self, data):
        path = self.store(data)
        for full in (False, True):
            with self.subTest(full=full), self.assertRaises(InvalidIndex):
                e2.verify(path, data[32:64].hex(), full=full)

    def test_exact_response_with_parent_and_alternates(self):
        path = self.store(self.valid)
        for full in (True, False):
            result = e2.verify(path, self.valid[32:64].hex(), full=full)
            self.assertEqual(result, dict(pin=path.stem, catalog=self.valid[32:64].hex(),
                                          sections=2, directoryBytes=384, bytes=1072, rows=4))
        for part in (self.whole, self.blake):
            data = image([part])
            path = self.store(data)
            self.assertEqual(e2.verify(path, data[32:64].hex()),
                             e2.verify(path, data[32:64].hex(), full=False))

    def test_independent_pins(self):
        path = self.store(self.valid)
        with self.assertRaises(InvalidIndex):
            e2.verify(path, "00" * 32)
        other = path.rename(self.root / ("00" * 32 + ".e2"))
        with self.assertRaises(InvalidIndex):
            e2.verify(other, self.valid[32:64].hex())

    def test_recomputed_header_pin_cannot_hide_malformed_geometry(self):
        for i in (0, 8, 10, 12, 15, 16, 23, 24, 31, 32, 63):
            changed = bytearray(self.valid)
            changed[i] ^= 128
            with self.subTest(offset=i):
                self.reject(changed)
        for data in (self.valid[:63], self.valid[:-1], self.valid + b"!", image(self.parts, extra=b"!")):
            self.reject(data)
        path = self.store(self.valid)
        with path.open("r+b") as output:
            output.truncate((128 << 20) + 1)
        with self.assertRaisesRegex(InvalidIndex, "budget"):
            e2.verify(path, self.valid[32:64].hex())

    def test_directory_rules_and_no_reordered_or_missing_sections(self):
        left, right = self.parts
        for parts in ([], self.parts[::-1], [self.blake, left], [left, left],
                      [(left[0], right[1]), (right[0], left[1])], [left, (right[0], b"")],
                      [(replace(left[0], level=0), left[1])], [(replace(left[0], level=2), left[1])]):
            self.reject(image(parts))
        self.reject(image([(left[0], b"")] * 4097))

    def test_untouched_columns_and_footer_are_always_checked(self):
        for offset in (64 + 32, 64 + 319, 384 + 130, -40, -1):
            changed = bytearray(self.valid)
            changed[offset] ^= 1
            with self.subTest(offset=offset):
                self.reject(changed)

    def test_resealed_header_and_bound_mismatches(self):
        entry, body = self.whole
        for offset in (0, 8, 10, 12, 14, 16, 20, 24, 63, 64, 96):
            changed = edit(body, offset, bytes([body[offset] ^ 1]))
            with self.subTest(offset=offset):
                self.reject(image([(replace(entry, digest=changed[-32:]), changed)]))

    def test_only_full_checks_resealed_bad_encoding(self):
        entry, body = self.whole
        changed = edit(body, 248, b"\x03")
        data = image([(replace(entry, digest=changed[-32:]), changed)])
        path = self.store(data)
        pin = data[32:64].hex()
        e2.verify(path, pin, full=False)
        with self.assertRaisesRegex(InvalidIndex, "Encoding"):
            e2.verify(path, pin)

    def test_copy_limit_includes_primary_even_with_another_key(self):
        a = encode("two", 2, bytes(32), [(b"abc", None), (b"def", None)])
        packs = [a] + [encode("copy", 2, i.to_bytes(32, "big"), [(b"abc", None)]) for i in range(1, 1025)]
        valid = image([segment(2, packs[:-1])])
        self.assertEqual(e2.verify(self.store(valid), valid[32:64].hex())["rows"], 1025)
        invalid = image([segment(2, packs)])
        with self.assertRaisesRegex(InvalidIndex, "Too many copies"):
            e2.verify(self.store(invalid), invalid[32:64].hex())
