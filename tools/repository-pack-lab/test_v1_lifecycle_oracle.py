"""Pack-bound split and sectioned lifecycle checks without the .NET writer."""

from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest

from test_v1_section_oracle import image
from test_v1_segment_oracle import catalog, edit, segment
from v1_lifecycle_oracle import check
from v1_pack_verifier import InvalidPack
from v1_segment_oracle import InvalidIndex
from v1_vectors import encode


class LifecycleOracleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.paths = [self.root / f"{n}.pack" for n in range(2)]
        raw = encode("raw", 2, b"A" * 32, [(b"", None), (b"abc", None)])
        alt = encode("zstd", 2, b"B" * 32, [(b"abc", bytes.fromhex("28b52ffd2003190000616263")),
                                         (b"", bytes.fromhex("28b52ffd2000010000"))])
        for path, pack in zip(self.paths, (raw, alt), strict=True):
            path.write_bytes(bytes.fromhex(pack["packHex"]))
        keys = sorted(bytes.fromhex(f["chunkId"]) for f in raw["frames"])
        self.parts = [segment(2, [raw, alt], {key}) for key in keys]

    def store(self, parts, split, parent=None):
        gic = catalog([entry for entry, _ in parts], parent)
        if split:
            for entry, data in parts:
                (self.root / (entry.digest.hex() + ".gix")).write_bytes(data)
            (self.root / (gic[-32:].hex() + ".gic")).write_bytes(gic)
            return gic[-32:].hex(), "split"
        data = image(parts, parent)
        pin = sha256(data[:64]).hexdigest()
        (self.root / (pin + ".e2")).write_bytes(data)
        return gic[-32:].hex(), pin

    def test_equal_witnesses_and_exact_parent(self):
        parent = sha256(b"delta").digest()
        gic, pin = self.store(self.parts, False, parent)
        e2 = check(self.root, gic, pin, self.paths[::-1], parent.hex())
        data = image(self.parts, parent)
        self.assertEqual(e2, dict(catalog=gic, pin=pin, parent=parent.hex(), sections=2, locations=4,
                                  packs=2, extras=2, bytes=len(data), sha256=sha256(data[64:]).hexdigest(),
                                  segments=[[e.digest.hex(), len(b)] for e, b in self.parts]))
        args = self.store(self.parts, True, parent)
        self.assertEqual(check(self.root, *args, self.paths, parent.hex()),
                         dict(e2, pin="split", bytes=len(data) - 64))
        for mode in (pin, "split"):
            for wrong in (None, "00" * 32):
                with self.assertRaisesRegex(InvalidIndex, "parent"):
                    check(self.root, gic, mode, self.paths, wrong)

    def test_blake_root_generation(self):
        pack = encode("blake", 1, bytes(32), [(b"abc", None)])
        self.paths[0].write_bytes(bytes.fromhex(pack["packHex"]))
        for split in (False, True):
            args = self.store([segment(1, [pack])], split)
            result = check(self.root, *args, self.paths[:1])
            self.assertEqual((result["parent"], result["locations"], result["extras"]), (None, 1, 0))

    def test_resealed_pack_digest_and_physical_row(self):
        entry, body = self.parts[1]
        # Two pack descriptors at the end. CRCs start after the five preceding location columns.
        for offset in (len(body) - 2 * 76, 64 + 32 + 4 + 2 * (4 + 4 + 8 + 4 + 4)):
            changed = edit(body, offset, bytes([body[offset] ^ 1]))
            parts = [self.parts[0], (replace(entry, digest=changed[-32:]), changed)]
            for split in (False, True):
                args = self.store(parts, split)
                with self.subTest(split=split, offset=offset), self.assertRaisesRegex(InvalidIndex, "mismatch"):
                    check(self.root, *args, self.paths)

    def test_omissions_and_bad_sources(self):
        for split in (False, True):
            with self.assertRaisesRegex(InvalidIndex, "row count"):
                check(self.root, *self.store(self.parts[:1], split), self.paths)
            with self.assertRaisesRegex(InvalidIndex, "row count"):
                check(self.root, *self.store(self.parts, split), self.paths[:1])
            with self.assertRaisesRegex(InvalidPack, "Duplicate"):
                check(self.root, *self.store(self.parts, split), self.paths[:1] * 2)
            entry, body = self.parts[0]
            with self.assertRaisesRegex(InvalidIndex, "L1"):
                check(self.root, *self.store([(replace(entry, level=0), body)], split), self.paths)
        path = self.paths[0]
        data = bytearray(path.read_bytes())
        data[64] ^= 1
        path.write_bytes(data)
        for split in (False, True):
            with self.assertRaises(InvalidPack):
                check(self.root, *self.store(self.parts, split), self.paths)

    def test_e2_requires_exact_file_even_with_good_split_siblings(self):
        self.store(self.parts, True)
        gic, pin = self.store(self.parts, False)
        path = self.root / (pin + ".e2")
        data = path.read_bytes()
        for offset in (0, 64, -1):
            corrupt = bytearray(data)
            corrupt[offset] ^= 1
            path.write_bytes(corrupt)
            with self.assertRaises(InvalidIndex):
                check(self.root, gic, pin, self.paths)
        for invalid in (data[:-1], data + b"!"):
            path.write_bytes(invalid)
            with self.assertRaises(InvalidIndex):
                check(self.root, gic, pin, self.paths)
        path.unlink()
        with self.assertRaises(FileNotFoundError):
            check(self.root, gic, pin, self.paths)
        with self.assertRaises(InvalidIndex):
            check(self.root, "../" + gic, "split", self.paths)
        with self.assertRaises(InvalidIndex):
            check(self.root, gic, pin.upper(), self.paths)
