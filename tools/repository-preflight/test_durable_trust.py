from dataclasses import replace
import unittest

from intent_model import InvalidIntent
from recovery_proposal_corpus import seeds
from durable_trust import Stored,Cut,admit,advance
from durable_trust_corpus import build,fixture,provision,witnesses,reference_seal


class DurableTrustTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows,cls.cuts,cls.limits,cls.inputs,cls.summary=build()

    def test_inventory(self):
        self.assertEqual(self.summary["matrix_validated"],12)
        self.assertEqual(self.summary["cut_validated"],18)
        self.assertEqual(self.summary["replay_denied"],4272)
        self.assertTrue(all(r["authority"]=="NONE" and r["ack_status"]=="UNKNOWN"
                            for r in self.rows+self.cuts))
        for row in self.limits:
            self.assertEqual(row["legitimate_prior"],row["hypothetical_joint_rollback"])
            self.assertFalse(row["distinguishable"])
            self.assertTrue(row["joint_rollback_outside_assumption"])

    def test_exact_commitment_and_topology(self):
        for c in seeds():
            cp,h,images,s=fixture(c)
            p=provision(cp,"independent")
            w=witnesses(p,h)
            self.assertEqual(admit(p,s["old"],w["old"]),cp)
            # A floor-only or generation-only check would accept these.
            for name in ("fork","old-renumbered","corrupt"):
                with self.assertRaises(InvalidIntent):
                    admit(p,s[name],w["new"])
            for kw in (dict(repository_domain="b1"*32),dict(source_domain="b2"*32),
                       dict(witness_domain="b3"*32),dict(suite=3-p.suite),
                       dict(identity=replace(p.identity,repository=bytes.fromhex("b4"*32))),
                       dict(binding=replace(p.binding,digest="b5"*32)),
                       dict(binding=replace(p.binding,transaction="b6"*32)),
                       dict(binding=replace(p.binding,pack="b7"*32)),
                       dict(binding=replace(p.binding,length=p.binding.length+1)),
                       dict(independent=False),dict(authenticated_current=False)):
                with self.subTest(case=c.key,mutation=kw),self.assertRaises(InvalidIntent):
                    admit(replace(p,**kw),s["old"],w["old"])
            # Source and Repository MAY share a rollback domain, provided
            # the external witness really is independent of both.
            shared=replace(p,source_domain=p.repository_domain)
            self.assertEqual(admit(shared,s["old"],reference_seal(shared,1,s["old"].history)),cp)

    def test_cas_and_ambiguous_cut(self):
        for c in seeds():
            cp,h,images,s=fixture(c)
            p=provision(cp,"independent")
            w=witnesses(p,h)
            before=advance(p,s["old"],w["old"],w["old"],h["new"][0],Cut.BEFORE_LOCAL)
            pending=advance(p,s["old"],w["old"],w["old"],h["new"][0],Cut.AFTER_LOCAL)
            committed=advance(p,s["old"],w["old"],w["old"],h["new"][0],Cut.AFTER_WITNESS)
            acked=advance(p,s["old"],w["old"],w["old"],h["new"][0],Cut.AFTER_ACK)
            self.assertEqual((committed.source,committed.witness),(acked.source,acked.witness))
            self.assertFalse(committed.ack_returned)
            self.assertTrue(acked.ack_returned)
            self.assertEqual(admit(p,before.source,before.witness),cp)
            with self.assertRaises(InvalidIntent):
                admit(p,pending.source,pending.witness)
            with self.assertRaises(InvalidIntent):
                advance(p,pending.source,pending.witness,pending.witness,
                        h["new"][0],Cut.AFTER_ACK)
            for ext in (h["old"][0],h["new"][0][:-1],h["new"][0]+b"0",
                        h["new"][0][:-1]+bytes([h["new"][0][-1]^1])):
                with self.assertRaises(InvalidIntent):
                    advance(p,s["old"],w["old"],w["old"],ext,Cut.AFTER_ACK)
            with self.assertRaises(InvalidIntent):
                advance(p,committed.source,committed.witness,w["old"],h["fork"][0],Cut.AFTER_ACK)
            with self.assertRaises(InvalidIntent):
                advance(p,committed.source,committed.witness,committed.witness,
                        h["fork"][0],Cut.AFTER_ACK)
            maxgen=(1<<64)-1
            exhausted=Stored(maxgen,s["old"].history)
            seal=reference_seal(p,maxgen,exhausted.history)
            with self.assertRaises(InvalidIntent):
                advance(p,exhausted,seal,seal,h["new"][0],Cut.AFTER_ACK)

    def test_malformed_inputs(self):
        for n in (False,0,-1,1<<64,1.0):
            with self.assertRaises(InvalidIntent):
                Stored(n,b"")
        with self.assertRaises(InvalidIntent):
            Stored(1,bytearray())
        with self.assertRaises(InvalidIntent):
            Stored(1,b"x"*1537)
