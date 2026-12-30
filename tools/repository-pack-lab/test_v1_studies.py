"""Fast checks on the two small, retained datasets. No benchmark in CI."""

import copy
import json
from pathlib import Path
import unittest

import v1_locations
import v1_scale


DATA = Path(__file__).resolve().parents[2] / "docs/research/results/data"


class StudyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scale_path = DATA / "REPO-PACK-001-20261230-004/results.json"
        cls.scale = json.loads(cls.scale_path.read_bytes())
        cls.locations = json.loads((DATA / "REPO-INDEX-003-20261230-001/results.json").read_bytes())

    def test_retained_runs_and_corpus_binding(self):
        v1_scale.audit(self.scale)
        v1_locations.audit(self.locations)
        self.assertEqual(self.locations["scaleSha256"], v1_scale.fingerprint(self.scale_path))
        self.assertEqual(self.locations["scaleRun"], self.scale["runId"])
        for name, profile in self.locations["profiles"].items():
            self.assertEqual(profile["source"], self.scale["oracle"][name])

    def test_wrong_order_and_wrong_frame_map_are_rejected(self):
        scale = copy.deepcopy(self.scale)
        rows = scale["samples"]
        rows[0], rows[1] = rows[1], rows[0]
        with self.assertRaises(ValueError):
            v1_scale.audit(scale)
        rows[0], rows[1] = rows[1], rows[0]
        rows[0]["observed"]["mapSha256"] = "00" * 32
        with self.assertRaises(ValueError):
            v1_scale.audit(scale)

    def test_lost_copy_and_wrong_cache_charge_are_rejected(self):
        for field in ("copy", "cache", "digest"):
            with self.subTest(field=field):
                study = copy.deepcopy(self.locations)
                row = study["profiles"]["mixed"]["measured"]["probes"]["copy"]
                if field == "copy":
                    row["answer"]["locations"] = 1
                elif field == "cache":
                    row["samples"][0]["metadataBytes"] -= 4
                else:
                    row["answer"]["resultSha256"] = "00" * 32
                with self.assertRaises(ValueError):
                    v1_locations.audit(study)
