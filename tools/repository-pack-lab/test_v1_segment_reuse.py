"""Independent repeated-lookup witnesses and checks on both retained runs."""

import contextlib
from copy import deepcopy
import io
import json
from pathlib import Path
from statistics import median
import unittest

import v1_segment_reuse as replay

DATA = Path(__file__).resolve().parents[2] / "docs/research/results/data"


class ReuseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.record = json.loads((DATA / "REPO-INDEX-006-20261231-003/results.json").read_bytes())

    @staticmethod
    def audit(data):
        with contextlib.redirect_stdout(io.StringIO()):
            replay.audit(data)

    def test_retained_run(self):
        self.audit(self.record)
        for name in ("near", "real", "edges"):
            single, spares = (self.record["cases"][name][mode]["samples"][1:] for mode in replay.MODES)
            self.assertTrue(all(x["opens"] == 0 for x in spares))
            self.assertTrue(all(x["opens"] > 0 for x in single))
            self.assertLessEqual(2 * median(x["cost"]["ms"] for x in spares),
                                 median(x["cost"]["ms"] for x in single))

    def test_original_invalid_peak_series_remains_rejected(self):
        prior = json.loads((DATA / "REPO-INDEX-006-20261231-002/results.json").read_bytes())
        with self.assertRaisesRegex(ValueError, "Invalid process counters"):
            self.audit(prior)

    def test_rejects_matching_but_wrong_answers_and_open_counts(self):
        for key, value in (("opens", 3), ("digest", "0" * 64), ("resident", 1 << 29)):
            data = deepcopy(self.record)
            for w in data["cases"]["cycle"].values():
                w["samples"][-1][key] = value
            with self.assertRaises(ValueError):
                self.audit(data)

    def test_every_observed_peak_counts(self):
        for field in ("exitPeak", "peak", "peakBound"):
            data = deepcopy(self.record)
            w = data["cases"]["real"]["single"]
            if field == "peak":
                w["samples"][2]["memory"]["peak"] = 2 << 30
            else:
                w[field] = 2 << 30
            with self.assertRaises(ValueError):
                self.audit(data)

    def test_rejects_a_foreign_catalog(self):
        data = deepcopy(self.record)
        for case in data["cases"]["near"].values():
            case["catalog"] = data["cases"]["real"]["single"]["catalog"]
        with self.assertRaises(ValueError):
            self.audit(data)
