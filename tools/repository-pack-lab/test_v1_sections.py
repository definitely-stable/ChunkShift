"""Audit the recorded matched dense reads, cache replay and E2 admission."""

from copy import deepcopy
import json
import unittest

import v1_sections as study


class SectionRecordTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = study.REPO / "docs/research/results/data/REPO-INDEX-002-20261231-004/results.json"
        cls.record = json.loads(path.read_bytes())

    def test_exact_record_and_query_coverage(self):
        study.audit(self.record)
        self.assertEqual(78, len(self.record["cases"]))
        self.assertEqual(90, sum(len(w["samples"]) for w in self.record["cases"]))
        for g in study.TARGETS:
            self.assertEqual(1, len(study.touched(g, 1)))
            self.assertEqual(self.record["stages"][str(g)]["sections"], len(study.touched(g, 1000)))
        self.assertEqual(7, len(study.touched(1, 8)))
        self.assertEqual(64, len(study.touched(1, 10_000)))

    def test_wrong_envelope_directory_or_admission(self):
        for path in (("oracle", "pin"), ("coverage", "packs"), ("coverage", "locations"),
                     ("coverage", "segmentsOpened"), ("coverage", "bytesOpened"), ("oracle", "directoryBytes")):
            d = deepcopy(self.record)
            d["stages"]["1"][path[0]][path[1]] = 0
            with self.subTest(path=path), self.assertRaises(ValueError):
                study.audit(d)

    def test_changed_reader_answer_order_or_counter(self):
        for field in ("pin", "keys", "repositorySha256", "directoryBytes", "maximumResidentBytes", "budget",
                      "hits", "digest", "opens", "bytes", "resident", "reused"):
            d = deepcopy(self.record)
            sample = next(w for w in d["cases"] if w["mode"] == "e2" and w["spares"])
            target = sample if field in sample else sample["samples"][1]
            self.assertIn(field, target)
            target[field] = -1
            with self.subTest(field=field), self.assertRaises(ValueError):
                study.audit(d)
        d = deepcopy(self.record)
        d["cases"][0], d["cases"][1] = d["cases"][1], d["cases"][0]
        with self.assertRaises(ValueError):
            study.audit(d)


if __name__ == "__main__":
    unittest.main()
