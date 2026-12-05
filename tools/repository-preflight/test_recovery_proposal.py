import copy
from dataclasses import replace
import pickle
import unittest

from intent_model import InvalidIntent
from recovery_proposal import Proposal, Scope, Session
from recovery_proposal_corpus import (FLOOR, LEASE, REVISION, build, fresh,
                                      requested, seeds, session, setup)


class RecoveryProposalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows, cls.matrix, cls.scenarios, cls.summary = build()

    def test_inventory(self):
        self.assertEqual(self.summary["case_validated"], 6)
        self.assertEqual(self.summary["matrix_validated"], 6)
        self.assertEqual(self.summary["scenario_validated"], 0)
        self.assertEqual(self.summary["replay_denied"], 22542)
        self.assertTrue(all(r["authority"] == "NONE" and r["ack_status"] == "UNKNOWN"
                            for r in self.rows + self.matrix + self.scenarios))

    def test_scope_and_identity(self):
        for c in seeds():
            cp, sample = setup(c)
            for scope in Scope:
                s = session(cp)
                if scope is requested(c):
                    p = s.issue(sample, scope)
                    r = s.consume(p, fresh(sample), scope)
                    self.assertEqual((r.authority, r.ack_status), ("NONE", "UNKNOWN"))
                else:
                    with self.assertRaises(InvalidIntent):
                        s.issue(sample, scope)
                self.assertEqual(s.state, "closed")

    def test_fail_closed_and_cross_session(self):
        c = next(seeds())
        cp, sample = setup(c)
        scope = requested(c)
        a, b = session(cp), session(cp)
        token_a, token_b = a.issue(sample, scope), b.issue(sample, scope)
        self.assertIsNot(token_a, token_b)
        with self.assertRaises(InvalidIntent):
            a.consume(token_b, fresh(sample), scope)
        with self.assertRaises(InvalidIntent):
            a.consume(token_a, fresh(sample), scope)
        self.assertEqual(b.consume(token_b, fresh(sample), scope).authority, "NONE")
        for bad in (None, {}, "token", Proposal(scope)):
            s = session(cp)
            token = s.issue(sample, scope)
            with self.assertRaises(InvalidIntent):
                s.consume(bad, fresh(sample), scope)
            with self.assertRaises(InvalidIntent):
                s.consume(token, fresh(sample), scope)

    def test_malformed_counters_and_missing_trust(self):
        c = next(seeds())
        cp, sample = setup(c)
        for kwargs in (dict(ordinal_floor=True), dict(ordinal_floor=-1),
                       dict(revision=1 << 64), dict(lease_id="invalid")):
            args = dict(lease_id=LEASE, revision=REVISION, ordinal_floor=FLOOR)
            args.update(kwargs)
            with self.assertRaises(InvalidIntent):
                Session(cp, **args)
        for kwargs in (dict(ordinal=True), dict(revision=-1), dict(suite=True),
                       dict(stable_exclusive=1)):
            with self.assertRaises(InvalidIntent):
                replace(sample, **kwargs)
        s = session(None)
        with self.assertRaises(InvalidIntent):
            s.issue(sample, requested(c))
        self.assertEqual(s.state, "closed")

    def test_no_retry_after_stale_or_revoked(self):
        c = next(seeds())
        cp, sample = setup(c)
        scope = requested(c)
        for action in ("same_ordinal", "aba", "revoke"):
            s = session(cp)
            p = s.issue(sample, scope)
            second = sample if action == "same_ordinal" else fresh(sample)
            if action == "aba":
                second = replace(second, revision=REVISION + 1)
            elif action == "revoke":
                s.revoke()
            with self.assertRaises(InvalidIntent):
                s.consume(p, second, scope)
            with self.assertRaises(InvalidIntent):
                s.consume(p, fresh(sample), scope)
            with self.assertRaises(InvalidIntent):
                s.issue(sample, scope)

    def test_session_and_proposal_cannot_be_duplicated(self):
        # Regression: copy.copy(pending_session) previously retained the exact
        # same Proposal while copying mutable session state, permitting two
        # successful consume calls through the two objects.
        for c in seeds():
            cp, sample = setup(c)
            scope = requested(c)
            s = session(cp)

            def reject_duplication(obj):
                for operation in (copy.copy, copy.deepcopy, pickle.dumps):
                    with self.subTest(case=c.key, phase=s.state,
                                      operation=operation.__name__), self.assertRaises(InvalidIntent):
                        operation(obj)

            reject_duplication(s)
            self.assertEqual(s.state, "new")
            token = s.issue(sample, scope)
            reject_duplication(s)
            reject_duplication(token)
            self.assertEqual(s.state, "pending")
            with self.assertRaises(InvalidIntent):
                s.__init__(cp, lease_id=LEASE, revision=REVISION, ordinal_floor=FLOOR)
            self.assertEqual(s.state, "pending")
            self.assertEqual(s.consume(token, fresh(sample), scope).authority, "NONE")
            self.assertEqual(s.state, "closed")
            reject_duplication(s)
            with self.assertRaises(InvalidIntent):
                s.__init__(cp, lease_id=LEASE, revision=REVISION, ordinal_floor=FLOOR)
            with self.assertRaises(InvalidIntent):
                s.consume(token, fresh(sample), scope)
            with self.assertRaises(InvalidIntent):
                s.issue(sample, scope)

    def test_equal_field_replacement_is_not_issued_proposal(self):
        for c in seeds():
            cp, sample = setup(c)
            scope = requested(c)
            s = session(cp)
            token = s.issue(sample, scope)
            replacement = replace(token)
            self.assertIsNot(replacement, token)
            self.assertIs(replacement.scope, token.scope)
            with self.assertRaises(InvalidIntent):
                s.consume(replacement, fresh(sample), scope)
            self.assertEqual(s.state, "closed")
            with self.assertRaises(InvalidIntent):
                s.consume(token, fresh(sample), scope)
