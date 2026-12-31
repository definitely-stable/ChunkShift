"""Audit REPO-INDEX-006 without recreating gigabytes of segment files."""

from copy import deepcopy
import json
from pathlib import Path
import unittest

import v1_segments as study

DATA = Path(__file__).resolve().parents[2] / "docs/research/results/data"


class SegmentStudyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads((DATA / "REPO-INDEX-006-20261231-001/results.json").read_bytes())

    def test_retained_run_and_projection(self):
        study.audit(self.data)
        self.assertEqual(study.projection(), {"local": 62_019_416_096, "allPacks": 100_000_416_096})
        self.assertEqual(study.token(1, 0)[:8], bytes.fromhex("0000000400000000"))
        self.assertLess(study.token(1), study.token(1, 1))
        self.assertLess(study.token(1, 1), study.token(2))

    def test_rejects_misreported_coverage_or_costs(self):
        changes = [
            ("scale", "result", "samples", -1, "spread", "segmentsOpened"),
            ("scale", "result", "samples", 0, "points", "bytesOpened"),
            ("scale", "result", "samples", 1, "local", 2, "hits"),
            ("copies", "result", 2, "inventory", "packRows"),
            ("copies", "result", 3, "batch", "hits"),
            ("mixed", "result", "merge", "bytesWritten"),
            ("mixed", "mergeOracle", "locations"),
            ("ceiling", "result", "peakTemporaryBytes"),
            ("ceiling", "result", "admission", "report", "bytesOpened"),
            ("blake", "oracle", "rows"),
            ("fanout", "result", "verified"),
        ]
        for path in changes:
            with self.subTest(path=path):
                data = deepcopy(self.data)
                field = data["workers"]
                for key in path[:-1]:
                    field = field[key]
                field[path[-1]] += 1
                with self.assertRaises(ValueError):
                    study.audit(data)

    def test_rejects_changed_pin_or_projected_measurement(self):
        for key in ("definitionSha256", "commit"):
            data = deepcopy(self.data)
            data[key] = "0" * len(data[key])
            with self.assertRaises(ValueError):
                study.audit(data)
        data = deepcopy(self.data)
        data["workers"]["scale"]["result"]["samples"].pop()
        with self.assertRaises(ValueError):
            study.audit(data)

    def test_failed_rss_gate_cannot_be_hidden(self):
        data = deepcopy(self.data)
        data["workers"]["scale"]["finish"]["peak"] = 2 << 30
        data["budgets"]["rss"] = True
        with self.assertRaises(ValueError):
            study.audit(data)
        data["budgets"]["rss"] = False
        study.audit(data)
