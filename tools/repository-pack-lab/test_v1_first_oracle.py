"""Independent tiny L1 split with two suites, a remapped pack and a sparse alternate."""

from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from test_v1_segment_oracle import catalog, edit, segment
import v1_first_oracle as first
import v1_segment_oracle as oracle
from v1_vectors import encode


class FirstReadTests(unittest.TestCase):
    def store(self, ext, data):
        path = self.root / (data[-32:].hex() + ext)
        path.write_bytes(data)
        return path

    def image(self, pair):
        ref, data = pair
        self.store(".gix", data)
        return ref

    def generation(self, entries, source=None):
        return self.store(".gic", catalog(entries, bytes.fromhex(source.stem) if source else None))

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.a = encode("a", 2, b"A" * 32, [(b"", None)])
        self.b = encode("b", 2, b"B" * 32, [(b"abc", None), (b"", None)])
        blake = encode("c", 1, b"C" * 32, [(b"abc", None)])
        self.blake = self.image(segment(1, [blake]))
        self.full = self.image(segment(2, [self.a, self.b]))
        self.left = self.image(segment(2, [self.b], {self.full.first}))
        self.right = self.image(segment(2, [self.a, self.b], {self.full.last}))
        self.source = self.generation([self.blake, self.full])
        self.child = self.generation([self.blake, self.left, self.right], self.source)
        self.packs = []
        for i, pack in enumerate((self.a, self.b, blake)):
            path = self.root / f"{i}.pack"
            path.write_bytes(bytes.fromhex(pack["packHex"]))
            self.packs.append(path)

    def test_exact_refinement(self):
        self.assertEqual(oracle.compare(self.source, self.packs)["locations"], 4)
        self.assertEqual(oracle.compare(self.child, self.packs)["locations"], 4)
        self.assertEqual(first.compare(self.source, self.child),
                         dict(source=self.source.stem, catalog=self.child.stem, sourceSegments=2, segments=3,
                              keys=3, copies=1, rows=4, packRows=4, bytes=812, catalogBytes=432))

    def test_predict_touches_interior_miss_and_skips_gap(self):
        for path in self.root.glob("*.gix"):
            path.unlink()
        middle = b"\xc0" * 32
        self.assertLess(self.full.first, middle)
        self.assertLess(middle, self.full.last)
        all_keys = [bytes(32), self.full.first, middle, self.full.last, b"\xff" * 32]
        self.assertEqual(first.predict(self.source, 2, iter(all_keys)), dict(opens=1, bytes=406, catalogBytes=320))
        self.assertEqual(first.predict(self.child, 2, iter(all_keys)), dict(opens=2, bytes=578, catalogBytes=432))
        self.assertEqual(first.predict(self.source, 2, [middle])["opens"], 1)
        self.assertEqual(first.predict(self.child, 2, [middle])["opens"], 0)
        self.assertEqual(first.predict(self.child, 1, [self.blake.first])["opens"], 1)
        self.assertEqual(first.predict(self.child, 1, [])["opens"], 0)
        self.assertEqual(first.predict(self.generation([]), 2, all_keys)["bytes"], 0)

    def test_reject_invalid_queries(self):
        for suite, keys in [(0, []), (True, []), (2, [b""]), (2, [bytes(33)]),
                            (2, [self.full.first] * 2), (2, [self.full.last, self.full.first])]:
            with self.subTest(suite=suite, keys=keys), self.assertRaises(oracle.InvalidIndex):
                first.predict(self.child, suite, keys)

    def test_reject_wrong_parent_unstable_order_missing_and_crossing(self):
        for child in (self.generation([self.blake, self.full]),
                      self.generation([self.blake, self.full], self.child),
                      self.generation([replace(self.blake, level=0), self.full], self.source),
                      self.generation([self.blake, self.right, self.left], self.source),
                      self.generation([self.blake, self.left], self.source)):
            with self.subTest(child=child), self.assertRaises(oracle.InvalidIndex):
                first.compare(self.source, child)
        with self.assertRaisesRegex(oracle.InvalidIndex, "crossing"):
            first.compare(self.child, self.generation([self.blake, self.full], self.child))
        empty = self.generation([])
        with self.assertRaisesRegex(oracle.InvalidIndex, "Trailing"):
            first.compare(empty, self.generation([self.blake], empty))

    def test_reject_missing_alternate(self):
        primary = self.image(segment(2, [self.a], {self.full.last}))
        with self.assertRaisesRegex(oracle.InvalidIndex, "Missing alternate"):
            first.compare(self.source, self.generation([self.blake, self.left, primary], self.source))

    def test_reject_reassigned_alternate_with_same_length(self):
        a = encode("a", 2, b"A" * 32, [(b"abc", None), (b"def", None)])
        b = encode("b", 2, b"B" * 32, [(b"abc", None)])
        ref, data = segment(2, [a, b])
        self.image((ref, data))
        source = self.generation([ref])
        changed = edit(data, 128, bytes([data[128] ^ 1]))
        edited = self.image((replace(ref, digest=changed[-32:]), changed))
        oracle.check_segment(changed, edited)
        with self.assertRaisesRegex(oracle.InvalidIndex, "Alternate parent"):
            first.compare(source, self.generation([edited], source))

    def test_reject_resealed_key_crc_and_pack_digest(self):
        path = self.root / (self.left.digest.hex() + ".gix")
        data = path.read_bytes()
        for offset, field in ((64, "Key"), (120, "Frame"), (158, "Pack descriptor")):
            changed = edit(data, offset, bytes([data[offset] ^ 1]))
            edited = self.image((replace(self.left, digest=changed[-32:],
                                         first=changed[64:96], last=changed[64:96]), changed))
            oracle.check_segment(changed, edited)
            with self.subTest(field=field), self.assertRaisesRegex(oracle.InvalidIndex, field):
                first.compare(self.source, self.generation([self.blake, edited, self.right], self.source))

    def test_reject_bad_length_digest_pin_or_limits(self):
        for path in (self.source, self.child, self.root / (self.full.digest.hex() + ".gix"),
                     self.root / (self.right.digest.hex() + ".gix")):
            data = path.read_bytes()
            for bad in (data + b"!", data[:-33] + bytes([data[-33] ^ 1]) + data[-32:]):
                path.write_bytes(bad)
                with self.subTest(path=path), self.assertRaises(oracle.InvalidIndex):
                    first.compare(self.source, self.child)
            path.write_bytes(data)
        with self.assertRaises(oracle.InvalidIndex):
            first.compare(self.source, self.child, replace(first.LIMITS, total_rows=3))
        with self.assertRaises(oracle.InvalidIndex):
            first.predict(self.root / "wrong.gic", 2, [])
