"""Independent fixtures for the pack-only generation and named-ref wire checks."""

from pathlib import Path
import tempfile
import unittest

from test_v1_segment_oracle import edit
from v1_repository_process import NAME, fixtures, independent, inspect


class RepositoryProcessTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.packs = fixtures()[:2]
        independent(self.dir, self.packs)
        self.state, self.catalog, self.entries = inspect(self.dir, self.packs, 1)
        self.ref = self.dir / f"ref-{NAME}.head"
        self.head = self.ref.read_bytes()
        self.gen = (self.dir / (self.state["generation"] + ".gen")).read_bytes()
        self.root = (self.dir / (self.state["root"] + ".root")).read_bytes()

    def _install(self, gen):
        (self.dir / (gen[-32:].hex() + ".gen")).write_bytes(gen)
        self.ref.write_bytes(edit(self.head, 64, gen[-32:]))

    def test_pinned_genesis_and_exact_alternates(self):
        self.assertEqual(self.state["generation"], "6f25840835ee81b9e839c419c7bd016dce010428a80665a6541c75bf06a57f80")
        self.assertEqual((self.state["locations"], self.entries[0].copies), (4, 2))
        self.ref.unlink()
        actual, _, _ = inspect(self.dir, self.packs[::-1], 1, generation=self.state["generation"])
        self.assertEqual(actual, self.state)
        with self.assertRaises(FileNotFoundError):
            inspect(self.dir, self.packs, 1)

    def test_resealed_wrong_reference_or_generation(self):
        for offset in (0, 8, 10, 12, 14, 16, 24, 32):
            self.ref.write_bytes(edit(self.head, offset, b"!"))
            with self.subTest(ref=offset), self.assertRaises(ValueError):
                inspect(self.dir, self.packs, 1)
        for offset in (0, 8, 10, 12, 14, 16, 24, 32):
            self._install(edit(self.gen, offset, b"!"))
            with self.subTest(generation=offset), self.assertRaises(ValueError):
                inspect(self.dir, self.packs, 1)

    def test_resealed_wrong_pack_descriptors(self):
        for offset in (0, 8, 10, 12, 14, 16, 20, 24, 63, 64, 66, 68, 100, 132, 140):
            root = edit(self.root, offset, b"!")
            (self.dir / (root[-32:].hex() + ".root")).write_bytes(root)
            self._install(edit(self.gen, 64, root[-32:]))
            with self.subTest(root=offset), self.assertRaises(ValueError):
                inspect(self.dir, self.packs, 1)

    def test_no_fallback_to_unpinned_metadata(self):
        path = self.catalog.with_name(self.entries[0].digest.hex() + ".gix")
        data = bytearray(path.read_bytes())
        data[64] ^= 1
        path.write_bytes(data)
        with self.assertRaises(ValueError):
            inspect(self.dir, self.packs, 1)
        path.unlink()
        with self.assertRaises(FileNotFoundError):
            inspect(self.dir, self.packs, 1)
        self.ref.write_bytes(self.head + b"!")
        with self.assertRaises(ValueError):
            inspect(self.dir, self.packs, 1)
