import itertools
import unittest

from intent_model import Binding, Effect, InvalidIntent, Kind, Observation, Record, Verdict
from intent_framing import FRAME_BYTES, ScanState, encode_history, scan
from anchor_model import AppendEffect, Attempt, Authority, Image, recover_current


class AnchorProtocolTests(unittest.TestCase):
    def setUp(self):
        self.ledger = bytes.fromhex("ab"*32)
        self.b = Binding("01"*32, "02"*32, "03"*32, 65850)
        self.i, self.p = Record(Kind.INTENT,self.b), Record(Kind.PREPARED,self.b)
        self.old_data, self.old_anchor = encode_history(self.ledger, ())
        self.intent_data, self.intent_anchor = encode_history(self.ledger, (self.i,))
        self.full_data, self.full_anchor = encode_history(self.ledger, (self.i,self.p))

    def fresh(self):
        authority, image = Authority(self.ledger), Image()
        self.assertTrue(authority.establish(image.data, Effect.ACK))
        return authority, image, Attempt(image,authority,self.b)

    def verdict(self, authority, image, observation=Observation.EXACT, owned=True):
        return recover_current(image,authority,self.b,observation,owned=owned)

    def intent(self, attempt):
        attempt.start_intent(AppendEffect.ACK)
        attempt.confirm_anchor(Effect.ACK)
        attempt.create()

    def test_bootstrap_outcomes_and_no_recreation(self):
        for effect in Effect:
            a = Authority(self.ledger)
            self.assertEqual(a.establish(b"",effect), effect is Effect.ACK)
            self.assertEqual(a.read(), None if effect is Effect.LOST_BEFORE else self.old_anchor)
            with self.assertRaises(InvalidIntent):
                a.establish(b"",Effect.ACK)
            a.lose()
            self.assertIs(self.verdict(a,Image(),Observation.ABSENT),Verdict.QUARANTINE)
            with self.assertRaises(InvalidIntent):
                a.establish(b"",Effect.ACK)
        a = Authority(self.ledger)
        with self.assertRaises(InvalidIntent):
            a.establish(self.intent_data,Effect.ACK)
        self.assertIsNone(a.read())
        a.lose()
        with self.assertRaises(InvalidIntent):
            a.establish(b"",Effect.ACK)

    def test_both_append_and_anchor_outcome_matrices(self):
        # 24 combinations; no confirmation call after an unacknowledged append.
        for prepared, ae, ce in itertools.product((False,True),AppendEffect,Effect):
            with self.subTest(prepared=prepared, append=ae, anchor=ce):
                a,img,t = self.fresh()
                if prepared:
                    self.intent(t)
                before, old = img.data, a.read()
                full, target = (self.full_data,self.full_anchor) if prepared else (self.intent_data,self.intent_anchor)
                cut = 17 if ae is AppendEffect.TORN else None
                if prepared:
                    t.start_prepared(complete=True,effect=ae,cut=cut)
                else:
                    t.start_intent(ae,cut=cut)
                if ae is AppendEffect.ACK:
                    self.assertEqual(t.phase,"anchor-pending")
                    self.assertEqual(a.read(),old)
                    with self.assertRaises(InvalidIntent):
                        t.create()
                    t.confirm_anchor(ce)
                else:
                    with self.assertRaises(InvalidIntent):
                        t.confirm_anchor(ce)
                expected_data = before if ae is AppendEffect.LOST_BEFORE else (
                    before+full[len(before):len(before)+17] if ae is AppendEffect.TORN else full)
                expected_anchor = target if ae is AppendEffect.ACK and ce is not Effect.LOST_BEFORE else old
                self.assertEqual(img.data,expected_data)
                self.assertEqual(a.read(),expected_anchor)
                acknowledged = ae is AppendEffect.ACK and ce is Effect.ACK
                self.assertEqual(t.phase, ("prepared-ack" if prepared else "intent-ack") if acknowledged else "stopped")
                observation = Observation.EXACT if prepared else Observation.ABSENT
                if expected_data == before:
                    verdict = Verdict.INTENT_ONLY if prepared else Verdict.NO_INTENT
                elif expected_anchor == target:
                    verdict = Verdict.PREPARED_REVIEW if prepared else Verdict.INTENT_ONLY
                else:
                    verdict = Verdict.QUARANTINE
                self.assertIs(self.verdict(a,img,observation),verdict)
                t.crash()
                with self.assertRaises(InvalidIntent):
                    t.confirm_anchor(Effect.ACK)
                with self.assertRaises(InvalidIntent):
                    t.create()

    def test_every_partial_frame_both_stages(self):
        for prepared, cut in itertools.product((False,True),range(1,FRAME_BYTES)):
            a,img,t = self.fresh()
            if prepared:
                self.intent(t)
                t.start_prepared(complete=True,effect=AppendEffect.TORN,cut=cut)
            else:
                t.start_intent(AppendEffect.TORN,cut=cut)
            with self.subTest(prepared=prepared,cut=cut):
                self.assertIs(scan(img.data,self.ledger,trusted_anchor=a.read()).state,ScanState.INCOMPLETE_TAIL)
                self.assertIs(self.verdict(a,img),Verdict.QUARANTINE)
                self.assertEqual(t.phase,"stopped")
                self.assertEqual(a.read(),self.intent_anchor if prepared else self.old_anchor)

    def test_crash_every_ordered_boundary(self):
        # 7 cuts around six live operations; no resumed attempt may progress.
        for cut in range(7):
            a,img,t = self.fresh()
            steps = (lambda:t.start_intent(AppendEffect.ACK),lambda:t.confirm_anchor(Effect.ACK),
                     t.create,lambda:t.start_prepared(complete=True,effect=AppendEffect.ACK),
                     lambda:t.confirm_anchor(Effect.ACK),t.crash)
            for step in steps[:cut]:
                step()
            t.crash()
            before = (img.data,a.read())
            for step in steps[:-1]:
                with self.assertRaises(InvalidIntent):
                    step()
            self.assertEqual((img.data,a.read()),before)
            expected = (Verdict.NO_INTENT,Verdict.QUARANTINE,Verdict.INTENT_ONLY,
                        Verdict.INTENT_ONLY,Verdict.QUARANTINE,Verdict.PREPARED_REVIEW,
                        Verdict.PREPARED_REVIEW)[cut]
            self.assertIs(self.verdict(a,img,Observation.ABSENT if cut<3 else Observation.EXACT),expected)

    def test_readback_change_or_stale_authority_stops_before_advance(self):
        for mode in ("bytes","lost","stale"):
            a,img,t = self.fresh()
            t.start_intent(AppendEffect.ACK)
            if mode=="bytes":
                img.data = b""
            elif mode=="lost":
                a.lose()
            else:
                # Fault-injection of an independent CAS winner; not a
                # concurrent-writer implementation.
                a._advance(self.old_anchor,self.intent_anchor,Effect.ACK)
            prior = a.read()
            with self.subTest(mode=mode),self.assertRaises(InvalidIntent):
                t.confirm_anchor(Effect.ACK)
            self.assertEqual(a.read(),prior)
            self.assertEqual(t.phase,"stopped")

    def test_lost_ack_not_live_permission_even_if_recovery_agrees(self):
        a,img,t = self.fresh()
        t.start_intent(AppendEffect.ACK)
        t.confirm_anchor(Effect.LOST_AFTER)
        self.assertIs(self.verdict(a,img,Observation.ABSENT),Verdict.INTENT_ONLY)
        with self.assertRaises(InvalidIntent):
            t.create()
        # New instance cannot replay the already reserved identity.
        with self.assertRaises(InvalidIntent):
            Attempt(img,a,self.b).start_intent(AppendEffect.ACK)
        a,img,t = self.fresh()
        self.intent(t)
        t.start_prepared(complete=True,effect=AppendEffect.ACK)
        t.confirm_anchor(Effect.LOST_AFTER)
        self.assertEqual(t.phase,"stopped")
        self.assertIs(self.verdict(a,img),Verdict.PREPARED_REVIEW)

    def test_failed_preparation_never_advances_even_for_exact_bytes(self):
        a,img,t = self.fresh()
        self.intent(t)
        t.start_prepared(complete=False,effect=AppendEffect.ACK)
        self.assertEqual((img.data,a.read(),t.phase),(self.intent_data,self.intent_anchor,"stopped"))
        self.assertIs(self.verdict(a,img),Verdict.INTENT_ONLY)
        with self.assertRaises(InvalidIntent):
            t.confirm_anchor(Effect.ACK)

    def test_rollback_and_freshness_boundary(self):
        a,img,t = self.fresh()
        self.intent(t)
        t.start_prepared(complete=True,effect=AppendEffect.ACK)
        t.confirm_anchor(Effect.ACK)
        self.assertIs(self.verdict(a,img),Verdict.PREPARED_REVIEW)
        for data in (self.old_data,self.intent_data):
            self.assertIs(self.verdict(a,Image(data)),Verdict.QUARANTINE)
        # An internally valid old pair is indistinguishable from the
        # genuine old state without a separate fresh authority.
        self.assertIs(scan(self.intent_data,self.ledger,trusted_anchor=self.intent_anchor).state,ScanState.ANCHORED)
        a.lose()
        self.assertIs(self.verdict(a,img),Verdict.QUARANTINE)
        self.assertIs(self.verdict(a,Image(self.intent_data)),Verdict.QUARANTINE)

    def test_invalid_cas_and_unanchored_start(self):
        a,img,t = self.fresh()
        for expected, proposed in ((self.intent_anchor,self.full_anchor),
                                  (self.old_anchor,self.full_anchor),
                                  (self.old_anchor,self.old_anchor)):
            with self.assertRaises(InvalidIntent):
                a._advance(expected,proposed,Effect.ACK)
            self.assertEqual(a.read(),self.old_anchor)
        img.data = self.intent_data
        with self.assertRaises(InvalidIntent):
            t.start_intent(AppendEffect.ACK)
        self.assertEqual(t.phase,"stopped")
        self.assertEqual(a.read(),self.old_anchor)
        a,img,t = self.fresh()
        t.start_intent(AppendEffect.ACK)
        t.confirm_anchor(Effect.ACK)
        a.lose()
        with self.assertRaises(InvalidIntent):
            t.create()
        self.assertEqual(t.phase,"stopped")
