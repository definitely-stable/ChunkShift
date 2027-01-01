"""Known-answer cost calculations and negative controls for the retained E2 traces."""

from copy import deepcopy
import json
from pathlib import Path
import unittest

import v1_ranges as study


class RangeProjectionTests(unittest.TestCase):
    def test_exact_wan_dependencies_and_prices(self):
        # Cold GIC + 16 GIXs. Exactly one MiB at 100 MiB/s takes 10 ms.
        a = study.project("direct", 1024, 16, (1 << 20) - 1024, True)
        self.assertEqual((17, 1 << 20), (a["requests"], a["bytes"]))
        self.assertEqual(dict(waves=3, serialMs=775, parallelMs=145, usdPerMillion=6.8),
                         a["profiles"]["wan-object-store"])
        # Both E2 metadata requests are serial. Two bodies fit one wave.
        b = study.project("joined", 1024, 2, (1 << 20) - 1024, True)
        self.assertEqual(dict(waves=3, serialMs=190, parallelMs=145, usdPerMillion=1.6),
                         b["profiles"]["wan-object-store"])
        self.assertEqual(4, b["requests"])
        self.assertEqual(38, b["profiles"]["regional-cloud-store"]["parallelMs"])
        self.assertEqual(400, b["profiles"]["high-latency-edge"]["parallelMs"])

    def test_hot_directory_and_all_hot(self):
        for mode in study.MODES:
            hit = study.project(mode, 7328, 0, 0, False)
            self.assertEqual((0, 0), (hit["requests"], hit["bytes"]))
            self.assertTrue(all(v == 0 for p in hit["profiles"].values() for v in p.values()))
            hot = study.project(mode, 7328, 9, 1 << 20, False)
            self.assertEqual(9, hot["requests"])
            self.assertEqual(100, hot["profiles"]["wan-object-store"]["parallelMs"])
        with self.assertRaises(ValueError):
            study.project("e2", 0, 0, 1, True)


class RangeRecordTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).resolve().parents[2] / "docs/research/results/data/REPO-INDEX-002-20261231-005"
        cls.record = json.loads((path / "results.json").read_bytes())

    def test_trace_and_model(self):
        study.audit(self.record)
        self.assertEqual(66, len(self.record["cases"]))
        self.assertEqual(78, sum(len(w["samples"]) for w in self.record["cases"]))
        for name, gets in (("point", [2, 3, 3]), ("adjacent", [9, 10, 3]),
                           ("scattered", [9, 10, 10]), ("dense", [65, 66, 10])):
            self.assertEqual(gets, [study.summary(self.record, 1, name, m)["requests"] for m in study.MODES])

    def test_dense_count_cap_sensitivity_on_the_separate_trace(self):
        # Offline only. Keep the 16 MiB ceiling and vary the section cap.
        w = next(w for w in self.record["cases"] if
                 w["mode"] == "e2" and w["scenario"] == "dense" and w["goal"] == 1)
        slots = [r["first"] for r in w["samples"][0]["ranges"]]
        for cap, gets, waves in ((1, 66, 10), (2, 34, 6), (4, 18, 4), (8, 10, 3), (16, 6, 3), (32, 6, 3)):
            spans = study.oracle.ranges(1, slots, 16 << 20, cap)
            total = sum(r["bytes"] for r in spans)
            self.assertEqual(w["samples"][0]["bytes"], total)
            model = study.project("joined", w["directoryBytes"], len(spans), total, True)
            self.assertEqual(gets, model["requests"])
            self.assertEqual(waves, model["profiles"]["wan-object-store"]["waves"])

    def test_wrong_range_cache_or_answer(self):
        for field in ("count", "offset", "first", "bytes"):
            d = deepcopy(self.record)
            w = next(w for w in d["cases"] if w["mode"] == "joined" and w["scenario"] == "dense")
            w["samples"][0]["ranges"][0][field] += 1
            with self.subTest(field=field), self.assertRaises(ValueError):
                study.audit(d)
        for field in ("resident", "digest", "reused", "opens", "hits", "keys", "bytes"):
            d = deepcopy(self.record)
            w = next(w for w in d["cases"] if w["mode"] == "joined" and w["scenario"] == "pressure")
            w["samples"][1][field] = -1
            with self.subTest(field=field), self.assertRaises(ValueError):
                study.audit(d)

    def test_wrong_transfer_and_pricing(self):
        for field in ("waves", "serialMs", "parallelMs", "usdPerMillion"):
            d = deepcopy(self.record)
            d["cases"][0]["samples"][0]["model"]["profiles"]["wan-object-store"][field] += 1
            with self.subTest(field=field), self.assertRaises(ValueError):
                study.audit(d)
        d = deepcopy(self.record)
        d["profiles"]["regional-cloud-store"]["parallel"] += 1
        with self.assertRaises(ValueError):
            study.audit(d)


if __name__ == "__main__":
    unittest.main()
