from dataclasses import replace
import unittest

from integrated_pack_observation import Result, Verdict
from reconciliation_observation import Observation
from intent_model import InvalidIntent
from recovery_decision import Disposition, decide
from recovery_decision_corpus import (COUNTS, build, evaluate, reference,
                                      replay_case, validate_rows)
from observation_state_space import Case


class RecoveryDecisionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows, cls.matrix, cls.provenance, cls.graph, cls.summary = build()
        cls.by_disposition = {}
        for row in cls.rows:
            cls.by_disposition.setdefault(row["decision"]["disposition"], row)

    def test_exact_inventory(self):
        self.assertEqual(self.summary["dispositions"], COUNTS)
        self.assertEqual(self.summary["review_candidates"], 6)
        self.assertEqual(self.summary["cases"], 21600)
        self.assertEqual(sum(r["accepted"] for r in self.matrix), 25)
        self.assertEqual(len(self.matrix), 182)
        self.assertEqual(len(self.provenance), 10)
        self.assertEqual(len(self.graph), 154)
        for row in self.by_disposition.values():
            self.assertEqual(replay_case(row["case"]), row)

    def test_malformed_and_impossible_results(self):
        class ForgedResult(Result):
            pass
        for bad in (None, {}, "PREPARED_PACK_EXACT_REVIEW",
                    Result("EXACT_OBSERVED_ONLY", Verdict.INTENT_PACK_EXACT),
                    Result(Observation.EXACT_OBSERVED_ONLY, "INTENT_PACK_EXACT"),
                    Result(Observation.EXACT_OBSERVED_ONLY, Verdict.PAIR_NOT_EXACT),
                    Result(Observation.UNSTABLE, Verdict.PREPARED_PACK_EXACT_REVIEW),
                    ForgedResult(Observation.EXACT_OBSERVED_ONLY, Verdict.INTENT_PACK_EXACT)):
            with self.subTest(bad=bad), self.assertRaises(InvalidIntent):
                decide(bad)
        d = decide(Result(Observation.EXACT_OBSERVED_ONLY,
                          Verdict.PREPARED_PACK_EXACT_REVIEW))
        self.assertEqual(d.disposition, Disposition.REVIEW_PREPARED)
        self.assertEqual((d.authority, d.ack_status), ("NONE", "UNKNOWN"))
        with self.assertRaises(ValueError):
            replay_case("invalid")

    def test_actual_policy_mutations_detected_for_each_disposition(self):
        # Alter the actual decision, not just a reported test flag.
        for name, row in self.by_disposition.items():
            c = Case.parse(row["case"])
            def mutant(obs):
                d = decide(obs)
                wrong = (Disposition.HOLD_PAIR if name == "REVIEW_PREPARED"
                         else Disposition.REVIEW_PREPARED)
                return replace(d, disposition=wrong)
            with self.subTest(disposition=name):
                self.assertNotEqual(evaluate(c, policy=mutant), reference(c))

    def test_corpus_negative_controls(self):
        for bad in (self.rows[:-1], self.rows + [self.rows[-1]],
                    [self.rows[1], self.rows[0], *self.rows[2:]]):
            with self.assertRaises(ValueError):
                validate_rows(bad)
        # Exact observation must not grant adoption or reconstruct an ACK.
        index = next(i for i, r in enumerate(self.rows)
                     if r["decision"]["disposition"] == "REVIEW_PREPARED")
        for field, value in (("authority", "ADOPT"), ("ack_status", "RETURNED"),
                             ("disposition", "REVIEW_ABORT")):
            bad = list(self.rows)
            row = bad[index]
            bad[index] = dict(row, decision=dict(row["decision"], **{field: value}))
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_rows(bad)

    def test_ack_and_rollback_are_not_decision_inputs(self):
        for suite in ("sha256", "blake3"):
            w = {r["origin"]: r for r in self.provenance if r["suite"] == suite}
            for a, b in (("before-ack", "after-ack"),
                         ("before-append", "hypothetical-joint-rollback")):
                self.assertNotEqual(w[a]["ack_returned"], w[b]["ack_returned"])
                self.assertEqual(w[a]["decision"], w[b]["decision"])
                self.assertEqual(w[a]["decision"]["ack_status"], "UNKNOWN")
        self.assertTrue(all(r["decision"]["authority"] == "NONE"
                            for r in self.rows + self.provenance + self.graph))
