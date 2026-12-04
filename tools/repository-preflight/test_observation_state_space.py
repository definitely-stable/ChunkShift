"""Exhaustive bounded cases, independent symbolic oracle and negative controls."""
import copy
from dataclasses import replace
import unittest
from observation_state_space import (CASE_COUNT,Case,cases,expected,evaluate,validate_rows,
    witnesses,corpus_manifest,canonical,fixtures)
from integrated_pack_observation import observe,Result,Verdict
from reconciliation_observation import Observation


class ObservationStateSpaceTests(unittest.TestCase):
    def test_complete_ordered_space(self):
        rows=[evaluate(c) for c in cases()]
        self.assertEqual(len(rows),21600)
        self.assertEqual(len({r["case"] for r in rows}),CASE_COUNT)
        coverage=validate_rows(rows)
        self.assertEqual(len(coverage["pairs"]),13)
        self.assertEqual(len(coverage["verdicts"]),14)
        for malformed in (rows[:-1],rows+[rows[-1]],[rows[1],rows[0],*rows[2:]]):
            with self.assertRaises(ValueError):
                validate_rows(malformed)
        bad=copy.deepcopy(rows);bad[-1]["actual"][2]="PUBLISH"
        with self.assertRaises(ValueError):
            validate_rows(bad)

    def test_replay_and_unknown_axis(self):
        c=Case("sha256","prepared","prepared","missing","stable","exact")
        self.assertEqual(Case.parse(c.key),c)
        self.assertEqual(evaluate(c)["actual"],["EXACT_OBSERVED_ONLY","PREPARED_PACK_EXACT_REVIEW","NONE"])
        for invalid in ("v2|"+c.key,c.key+"|extra",c.key.replace("|exact","|typo"),None):
            with self.assertRaises(ValueError):
                Case.parse(invalid)

    def test_precedence_and_independent_oracle(self):
        c=Case("blake3","missing","unavailable","residual","unstable","exact")
        self.assertEqual(expected(c),("UNSTABLE","PAIR_NOT_EXACT","NONE"))
        self.assertTrue(evaluate(c)["passed"])
        self.assertEqual(expected(replace(c,stability="stable"))[0],"UNAVAILABLE")
        # Fault-injected classifier responses must fail even when they are
        # plausible enum values and report no authority.
        def optimistic(*args,**kwargs):
            return Result(Observation.EXACT_OBSERVED_ONLY,Verdict.PREPARED_PACK_EXACT_REVIEW)
        self.assertFalse(evaluate(c,classifier=optimistic)["passed"])
        def ignore_binding(*args,**kwargs):
            result=observe(*args,**kwargs)
            return replace(result,verdict=Verdict.INTENT_PACK_EXACT)
        conflict=Case("sha256","tx-conflict","tx-conflict","missing","stable","exact")
        self.assertEqual(expected(conflict)[1],"BINDING_CONFLICT")
        self.assertFalse(evaluate(conflict,classifier=ignore_binding)["passed"])

    def test_provenance_collisions_and_corpus_determinism(self):
        rows=witnesses()
        self.assertEqual(len(rows),10)
        for suite in ("sha256","blake3"):
            w={r["origin"]:r for r in rows if r["suite"]==suite}
            for a,b in (("before-ack","after-ack"),("before-append","hypothetical-joint-rollback")):
                self.assertEqual(w[a]["case"],w[b]["case"])
                self.assertEqual(w[a]["result"],w[b]["result"])
                self.assertNotEqual(w[a]["ack_returned"],w[b]["ack_returned"])
            self.assertEqual(w["ledger-ahead"]["result"],["UNANCHORED_EXTENSION","PAIR_NOT_EXACT","NONE"])
        before=canonical(corpus_manifest())
        fixtures.cache_clear()
        self.assertEqual(before,canonical(corpus_manifest()))
