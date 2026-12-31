"""Audit the immutable first-read record, including failed accounting and provenance cases."""

from copy import deepcopy
import json
from pathlib import Path
import struct
import unittest

import v1_first as first
import v1_first_fit as fit
from v1_first_map import ordinals

DATA = Path(__file__).resolve().parents[2] / "docs/research/results/data"


class FirstReadRecordTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.record = json.loads((DATA / "REPO-INDEX-002-20261231-001/results.json").read_bytes())

    def test_exact_record(self):
        first.audit(self.record)
        for profile in ("1M", "10M", "100M"):
            for goal in first.GOALS[profile]:
                parts = first.synthetic(profile, goal)
                self.assertEqual(sum(p.keys for p in parts), first.original(profile)["keys"])
                self.assertLessEqual(max(p.size for p in parts), goal * first.MIB)

    def test_shared_answer_error_or_query_substitution(self):
        for field in ("digest", "keys", "catalog"):
            bad = deepcopy(self.record)
            for item in bad["cases"]:
                item[field] = "0" * 64
            with self.subTest(field=field), self.assertRaises(ValueError):
                first.audit(bad)

    def test_missing_reordered_or_misattributed_controls(self):
        for change in ("drop", "swap", "dll", "legacy"):
            bad = deepcopy(self.record)
            if change == "drop":
                bad["cases"].pop()
            elif change == "swap":
                bad["cases"].reverse()
            elif change == "dll":
                bad["parentSha256"] = bad["binariesSha256"][first.ASSEMBLY]
            else:
                bad["compatibility"]["hits"] -= 1
            with self.subTest(change=change), self.assertRaises(ValueError):
                first.audit(bad)

    def test_independent_bytes_limits_and_admission(self):
        for field in ("opens", "bytes", "catalogBytes", "maximumResidentBytes", "resident", "exitPeak"):
            bad = deepcopy(self.record)
            bad["cases"][0][field] = 2 << 30
            with self.subTest(field=field), self.assertRaises(ValueError):
                first.audit(bad)
        bad = deepcopy(self.record)
        bad["admission"]["rows"] -= 1
        with self.assertRaises(ValueError):
            first.audit(bad)

    def test_failure_to_preserve_map_or_header(self):
        for field in ("directory", "comparison", "bytesWritten"):
            bad = deepcopy(self.record)
            stage = bad["stages"]["real-1048576"]
            if field == "directory":
                stage[field] = stage[field][:-2]
            elif field == "comparison":
                stage[field]["copies"] += 1
            else:
                stage[field] -= 1
            with self.subTest(field=field), self.assertRaises(ValueError):
                first.audit(bad)

    def test_independent_projection_at_pack_boundaries(self):
        for start, count in ((0, 4000), (3999, 2), (4000, 4001), (12_345, 16_900)):
            expected = b"".join(struct.pack("<I", i // 4000 - start // 4000) for i in range(start, start + count))
            self.assertEqual(expected, b"".join(ordinals(start, count)))


class WindowReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records = [json.loads((DATA / f"REPO-INDEX-002-20261231-{n}/results.json").read_bytes())
                       for n in ("002", "003")]

    def test_both_orders_and_the_exact_control_binary(self):
        for record in self.records:
            fit.audit(record)
            self.assertEqual(fit.reference()[0]["binariesSha256"][first.ASSEMBLY], record["exactSha256"])
        for left, right in zip(*(record["cases"] for record in self.records), strict=True):
            self.assertNotEqual(left["mode"], right["mode"])
            for field in ("catalog", "keys", "digest", "opens", "bytes"):
                self.assertEqual(left[field], right[field])

    def test_cannot_charge_only_the_final_short_object(self):
        bad = deepcopy(self.records[-1])
        w = next(w for w in bad["cases"] if w["name"] == "spread" and w["mode"] == "capacity")
        w["resident"] = fit.capacities("100M", "spread", 1)[0]
        with self.assertRaisesRegex(ValueError, "storage"):
            fit.audit(bad)

    def test_wrong_loaded_binary_and_order_rejected(self):
        bad = deepcopy(self.records[-1])
        bad["cases"][0]["repositorySha256"] = bad["cases"][1]["repositorySha256"]
        with self.assertRaisesRegex(ValueError, "binary"):
            fit.audit(bad)
        bad = deepcopy(self.records[-1])
        bad["cases"][0], bad["cases"][1] = bad["cases"][1], bad["cases"][0]
        with self.assertRaisesRegex(ValueError, "order"):
            fit.audit(bad)
