"""Mutation controls for the retained REPO-INGEST-005 capture."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from check import audit, physical


DATA = (Path(__file__).resolve().parents[3] / "docs/research/results/data" /
        "REPO-INGEST-005-20270101-001")


class AccountingChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.capture = json.loads((DATA / "results.json").read_bytes())
        cls.sources = (DATA / "sources.json").read_bytes()

    def test_capture(self):
        audit(self.capture, sources=self.sources)

    def test_reject_incomplete_or_unpinned_run(self):
        for key, value in (("cells", self.capture["cells"][:-1]), ("cpu", [0, 1]),
                           ("protocol", "0" * 64), ("run", "experiment"),
                           ("sources", "0" * 64), ("binaries", {})):
            with self.subTest(key=key), self.assertRaises(ValueError):
                audit({**self.capture, key: value}, sources=self.sources)

    def test_reject_inconsistent_channels(self):
        for field in ("calls", "bytes", "times"):
            for lane in range(3):
                doc = deepcopy(self.capture)
                doc["cells"][1][field][lane] = 1 if field == "calls" else 0
                with self.subTest(field=field, lane=lane), self.assertRaises(ValueError):
                    audit(doc)

    def test_reject_bad_control(self):
        for field, value in (("Temp", 1), ("Moves", 7), ("code", True), ("ordinal", 5),
                             ("exit", False), ("cpuNs", 1), ("Peak", 1), ("overhead", 0)):
            doc = deepcopy(self.capture)
            doc["cells"][1][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                audit(doc)
        for field, value in (("times", [1, 0, 0]), ("bytes", [0, 0, 1]), ("overhead", 1)):
            doc = deepcopy(self.capture)
            doc["cells"][0][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                audit(doc)

    def test_missing_packs_are_not_a_successful_replay(self):
        with tempfile.TemporaryDirectory() as empty, self.assertRaisesRegex(ValueError, "missing"):
            physical(Path(empty), self.capture["cells"][0])

