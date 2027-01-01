"""Small end-to-end controls for the post-publication series oracle."""

from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from test_v1_segment_oracle import catalog, edit, seal, segment
from v1_repository_process import ROW, _pack_bytes, _row
from v1_series_oracle import verify_series
from v1_vectors import encode


class SeriesOracleTests(unittest.TestCase):
    def series(self, mode):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        directory = Path(temp.name)
        space = bytes(range(32))
        folder = directory / ("idx-" + space.hex())
        folder.mkdir()
        packs = [encode("extra", 2, bytes([i]) * 32, [(b"shared", None), (bytes([i]), None)]) for i in range(4)]

        def save(data, suffix):
            path = folder if suffix in (".gic", ".gix") else directory
            (path / (data[-32:].hex() + suffix)).write_bytes(data)
            return data[-32:]

        def add(group, level, selected=None):
            e, data = segment(2, group, selected)
            save(data, ".gix")
            return replace(e, level=level)

        previous, parent, entries, states = bytes(32), None, (), []
        for i, pack in enumerate(packs):
            (directory / (pack["packId"] + ".pack")).write_bytes(_pack_bytes(pack))
            if i == 3:
                if mode == "stable":
                    entries = (add(packs[:3], 1),)
                elif mode == "duplicate":
                    # Replace one unique physical row with the first delta's shared row a second time.
                    shared = {sha256(b"shared").digest()}
                    entries = (entries[1], add(packs[1:3], 0, shared), entries[-1])
                else:
                    entries = (add(packs[1:3], 0), entries[-1])
                parent = save(catalog(entries, bytes(32) if mode == "divergent" else parent), ".gic")
            entries = (add([pack], int(i == 0)), *entries)
            parent = save(catalog(entries, parent), ".gic")
            root = save(seal(struct.pack("<8sHH4xI44x", b"CSROOT01", 1, 64, i + 1) +
                             b"".join(ROW.pack(*_row(p)) for p in packs[:i + 1])), ".root")
            previous = save(seal(struct.pack("<8sHHH2xQ8x", b"CSREPG01", 1, 160, int(i != 0), i + 1) +
                                 previous + root + parent + space), ".gen")
            states.append(dict(sequence=i + 1, generation=previous.hex(), catalog=parent.hex(), root=root.hex()))
        (directory / "ref-main.head").write_bytes(seal(struct.pack("<8sHH4xQ8x", b"CSREF001", 1, 96, 4)
                                                       + sha256(b"main").digest() + previous))
        states[0].update(space=space.hex(), packs=1, locations=2)
        return directory, states[0], packs[1:], states[1:]

    def test_both_compactions_preserve_every_location(self):
        for mode, l0, stable_bytes in [("delta", 2, 0), ("stable", 1, 96 + 62 * 4 + 34 * 2 + 76 * 3)]:
            steps = verify_series(*self.series(mode))
            self.assertEqual([s["locations"] for s in steps], [4, 6, 8])
            self.assertEqual([s["l0"] for s in steps], [1, 2, l0])
            self.assertEqual([s["stable"] for s in steps], [1] * 3)
            self.assertEqual([s["stableBytesChanged"] for s in steps], [0, 0, stable_bytes])
            self.assertEqual(steps[-1]["addedGixBytes"], 296 + (stable_bytes or 96 + 62 * 3 + 34 + 76 * 2))
            self.assertEqual(steps[-1]["activeGixBytes"], steps[-1]["addedGixBytes"] + (296 if l0 == 2 else 0))

    def test_resealed_intermediate_cannot_hide_a_duplicate_or_divergent_parent(self):
        for mode, error in [("duplicate", "Physical coverage"), ("divergent", "Compaction ancestry")]:
            with self.subTest(mode=mode), self.assertRaisesRegex(ValueError, error):
                verify_series(*self.series(mode))

    @patch("v1_series_oracle.DECODE_ROWS", 0)
    def test_large_seed_is_pinned_and_must_keep_its_stable_ranges(self):
        args = self.series("delta")
        verify_series(*args)
        with self.assertRaisesRegex(ValueError, "Unexpected large stable change"):
            verify_series(*self.series("stable"))
        first = args[0] / (args[1]["generation"] + ".gen")
        first.write_bytes(edit(first.read_bytes(), 64, b"!"))
        with self.assertRaises(ValueError):
            verify_series(*args)

    def test_corruption_after_compaction_including_retired_images(self):
        for kind in (".gix", ".gic", ".gen", ".root", ".pack", ".head"):
            args = self.series("stable")
            path = next(args[0].rglob("*" + kind))
            data = bytearray(path.read_bytes())
            data[-1] ^= 1
            path.write_bytes(data)
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                verify_series(*args)
