import copy
import unittest

from observation_counterexamples import (
    MUTANTS, build, graph_probes, replay_counterexample, verify_report,
)


class CounterexampleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows, cls.minima = build()
        cls.probes, cls.resumes = graph_probes()

    def test_exact_domain_and_minimal_replay(self):
        self.assertEqual(len(self.rows), 114)
        self.assertEqual([m["length"] for m in self.minima], [15, 15, 40, 41, 5, 2, 50, 50])
        self.assertEqual(set(m["mutant"] for m in self.minima), set(MUTANTS))
        for m in self.minima:
            row = replay_counterexample(m["mutant"], m["path"])
            self.assertIn(m["property"], row["violations"])
            self.assertEqual(row["length"], m["length"])

    def test_inventory_and_witness_mutations_rejected(self):
        for bad in (self.rows[:-1], self.rows + [self.rows[-1]],
                    list(reversed(self.rows))):
            with self.assertRaises(ValueError):
                verify_report(bad, self.minima, self.probes, self.resumes)
        bad = copy.deepcopy(self.rows)
        bad[0]["violations"] = []
        with self.assertRaises(ValueError):
            verify_report(bad, self.minima, self.probes, self.resumes)

    def test_nonminimal_and_false_certificate_rejected(self):
        bad = copy.deepcopy(self.minima)
        later = next(r for r in self.rows if r["mutant"] == bad[0]["mutant"]
                     and r["length"] > bad[0]["length"])
        bad[0].update(length=later["length"], path=later["path"])
        with self.assertRaises(ValueError):
            verify_report(self.rows, bad, self.probes, self.resumes)
        for name, path in (("bogus", ["ok"]), ("ack-on-failed-return", ["stop-before"]),
                           ("resume-after-stop", ["resume"]), ("resume-after-stop", [1])):
            with self.assertRaises(ValueError):
                replay_counterexample(name, path)

    def test_authority_mutation_is_synthetic_and_both_suites(self):
        row = replay_counterexample(self.minima[-1]["mutant"], self.minima[-1]["path"])
        self.assertEqual([o["suite"] for o in row["observations"]], ["sha256", "blake3"])
        self.assertEqual([o["result"][2] for o in row["observations"]], ["ADOPT", "ADOPT"])
        self.assertIn("OBSERVATION_NO_AUTHORITY", row["violations"])
        self.assertIn("OBSERVATION_MATCH", row["violations"])
