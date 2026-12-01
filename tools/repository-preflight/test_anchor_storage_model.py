import hashlib
import itertools
import unittest
from dataclasses import replace
from anchor_framing import BODY, DOMAIN, RECORD_BYTES, Identity, Record, decode, encode
from anchor_storage_model import (Read, ReadKind, Relation, Step, WriteAttempt,
                                  plan_advance, plan_bootstrap, relation, sequence)
from intent_framing import Anchor, MAX_RECORDS, encode_history, encode_frame
from intent_model import Binding, Effect, InvalidIntent, Kind, Record as LedgerRecord


class AnchorStorageContractTests(unittest.TestCase):
    def setUp(self):
        self.identity = Identity(bytes.fromhex("cd"*32), bytes.fromhex("ab"*32))
        b = Binding("01"*32,"02"*32,"03"*32,65850)
        self.i = LedgerRecord(Kind.INTENT,b)
        self.p = LedgerRecord(Kind.PREPARED,b)
        self.images = [encode_history(self.identity.ledger,r) for r in
                       ((),(self.i,),(self.i,self.p))]
        self.raw = [encode(Record(self.identity,a)) for _,a in self.images]
        self.missing = Read(ReadKind.MISSING)

    def advance(self,n=0):
        return plan_advance(self.identity,Read(ReadKind.BYTES,self.raw[n]),
                            self.images[n][0],self.images[n+1][0],ledger_append_ack=True)

    def bootstrap(self):
        return plan_bootstrap(self.identity,self.missing,b"",
                              virgin_allocation=True,ledger_create_ack=True)

    def evidence(self,p,s):
        if s in (Step.CHECK_CURRENT,Step.RECHECK_CURRENT):
            return self.missing if p.bootstrap else Read(ReadKind.BYTES,p.prior)
        if s is Step.VERIFY_TEMP:
            return p.proposed
        if s is Step.VERIFY_CURRENT:
            return Read(ReadKind.BYTES,p.proposed)
        if s is Step.VERIFY_LEDGER:
            return p.after
        return None

    def test_wire_layout(self):
        self.assertEqual((BODY.size,RECORD_BYTES),(128,160))
        for n,(_,a) in enumerate(self.images):
            body=(b"CSALAB01"+b"\x00\x01"+bytes(6)+self.identity.repository+
                  self.identity.ledger+n.to_bytes(8,"big")+a.tip+bytes(8))
            self.assertEqual(self.raw[n],body+hashlib.sha256(b"ChunkShift.AnchorLab.Record.v1\0"+body).digest())
            self.assertEqual(decode(self.raw[n],self.identity),Record(self.identity,a))
        edge=Record(self.identity,Anchor(self.identity.ledger,MAX_RECORDS,b"\x01"*32))
        self.assertEqual(decode(encode(edge),self.identity),edge)

    def test_every_truncation_and_bit_flip(self):
        for raw in self.raw:
            for n in range(RECORD_BYTES):
                with self.assertRaises(InvalidIntent):
                    decode(raw[:n],self.identity)
            for bit in range(RECORD_BYTES*8):
                bad=bytearray(raw)
                bad[bit//8]^=1<<(bit%8)
                with self.assertRaises(InvalidIntent):
                    decode(bytes(bad),self.identity)
            with self.assertRaises(InvalidIntent):
                decode(raw+b"\0",self.identity)

    def test_rehashed_invalid_fields_and_foreign_identity(self):
        raw=self.raw[0]
        for offset in (0,9,11,12,16,48,80,88,120):
            body=bytearray(raw[:-32])
            body[offset]^=1
            body=bytes(body)
            with self.subTest(offset=offset),self.assertRaises(InvalidIntent):
                decode(body+hashlib.sha256(DOMAIN+body).digest(),self.identity)
        for expected in (Identity(b"\x01"*32,self.identity.ledger),
                         Identity(self.identity.repository,b"\x01"*32)):
            with self.assertRaises(InvalidIntent):
                decode(raw,expected)
        for repo,ledger in ((bytes(32),self.identity.ledger),(self.identity.repository,bytes(32))):
            with self.assertRaises(InvalidIntent):
                Identity(repo,ledger)
        with self.assertRaises(InvalidIntent):
            decode(bytearray(raw),self.identity)

    def test_bootstrap_admission(self):
        self.assertEqual(self.bootstrap().proposed,self.raw[0])
        for current,image,virgin,ack in itertools.product(
                (self.missing,Read(ReadKind.UNAVAILABLE),Read(ReadKind.BYTES,b""),
                 Read(ReadKind.BYTES,self.raw[0])),(b"",self.images[1][0]),
                (False,True),(False,True)):
            if (current,image,virgin,ack)==(self.missing,b"",True,True):
                continue
            with self.assertRaises(InvalidIntent):
                plan_bootstrap(self.identity,current,image,virgin_allocation=virgin,ledger_create_ack=ack)

    def test_exact_append_admission(self):
        for n in (0,1):
            self.assertEqual(self.advance(n).proposed,self.raw[n+1])
        old=Read(ReadKind.BYTES,self.raw[0])
        a,b,c=(v[0] for v in self.images)
        malformed=bytearray(b)
        malformed[-1]^=1
        for cur,before,after,ack in ((old,a,b,False),(old,a,a,True),(old,a,c,True),
             (old,b,c,True),(Read(ReadKind.BYTES,self.raw[1]),a,b,True),
             (old,a,bytes(malformed),True),(old,b,b+b,True),(Read(ReadKind.UNAVAILABLE),a,b,True),
             (Read(ReadKind.BYTES,b""),a,b,True)):
            with self.assertRaises(InvalidIntent):
                plan_advance(self.identity,cur,before,after,ledger_append_ack=ack)
        tail=encode_frame(self.identity.ledger,2,self.images[1][1].tip,self.i)
        with self.assertRaises(InvalidIntent):
            plan_advance(self.identity,Read(ReadKind.BYTES,self.raw[1]),b,b+tail,ledger_append_ack=True)

    def test_relative_observation_not_ack(self):
        p=self.advance()
        for observed,want in ((self.missing,Relation.MISSING),
            (Read(ReadKind.UNAVAILABLE),Relation.UNAVAILABLE),(Read(ReadKind.BYTES,b""),Relation.INVALID),
            (Read(ReadKind.BYTES,self.raw[0]),Relation.OLD),
            (Read(ReadKind.BYTES,self.raw[1]),Relation.NEW),
            (Read(ReadKind.BYTES,self.raw[2]),Relation.OTHER)):
            self.assertIs(relation(p,observed),want)
        self.assertIs(relation(self.bootstrap(),self.missing),Relation.PRIOR_ABSENT)
        self.assertFalse(WriteAttempt(p,exclusive_writer=True).acknowledged)

    def test_order_and_ack_all_modes(self):
        for p in (self.bootstrap(),self.advance(),self.advance(1)):
            a=WriteAttempt(p,exclusive_writer=True)
            steps=sequence(p.bootstrap)
            self.assertEqual(len(steps),14)
            self.assertEqual(steps[8],Step.INSTALL_EXCLUSIVE if p.bootstrap else Step.REPLACE_CURRENT)
            for s in steps:
                self.assertIs(a.next_step,s)
                self.assertEqual(a.step(s,Effect.ACK,evidence=self.evidence(p,s)),s is Step.RETURN_ACK)
            self.assertTrue(a.acknowledged)
            with self.assertRaises(InvalidIntent):
                a.step(Step.RETURN_ACK,Effect.ACK)

    def test_every_uncertain_step_and_crash_cut(self):
        for p in (self.bootstrap(),self.advance(),self.advance(1)):
            steps=sequence(p.bootstrap)
            for cut,effect in itertools.product(range(len(steps)),(Effect.LOST_BEFORE,Effect.LOST_AFTER)):
                a=WriteAttempt(p,exclusive_writer=True)
                for s in steps[:cut]:
                    a.step(s,Effect.ACK,evidence=self.evidence(p,s))
                self.assertFalse(a.step(steps[cut],effect))
                self.assertFalse(a.acknowledged)
                self.assertIsNone(a.next_step)
                with self.assertRaises(InvalidIntent):
                    a.step(steps[cut],Effect.ACK,evidence=self.evidence(p,steps[cut]))
            for cut in range(len(steps)):
                a=WriteAttempt(p,exclusive_writer=True)
                for s in steps[:cut]:
                    a.step(s,Effect.ACK,evidence=self.evidence(p,s))
                a.abort()
                self.assertFalse(a.acknowledged)
                self.assertIsNone(a.next_step)

    def test_stale_mismatch_and_wrong_order_poison(self):
        p=self.advance()
        for target,bad in ((Step.CHECK_CURRENT,self.missing),(Step.RECHECK_CURRENT,Read(ReadKind.BYTES,p.proposed)),
                           (Step.VERIFY_TEMP,p.prior),(Step.VERIFY_CURRENT,Read(ReadKind.BYTES,p.prior)),
                           (Step.VERIFY_LEDGER,p.before)):
            a=WriteAttempt(p,exclusive_writer=True)
            for s in sequence(False):
                if s is target:
                    break
                a.step(s,Effect.ACK,evidence=self.evidence(p,s))
            with self.assertRaises(InvalidIntent):
                a.step(target,Effect.ACK,evidence=bad)
            self.assertIsNone(a.next_step)
            self.assertFalse(a.acknowledged)
        a=WriteAttempt(p,exclusive_writer=True)
        with self.assertRaises(InvalidIntent):
            a.step(Step.REPLACE_CURRENT,Effect.ACK)
        self.assertIsNone(a.next_step)
        for plan,lease in ((p,False),(replace(p,proposed=self.raw[2]),True)):
            with self.assertRaises(InvalidIntent):
                WriteAttempt(plan,exclusive_writer=lease)

    def test_lost_final_ack_new_observation_never_reopens(self):
        p=self.advance(1)
        a=WriteAttempt(p,exclusive_writer=True)
        for s in sequence(False)[:-1]:
            a.step(s,Effect.ACK,evidence=self.evidence(p,s))
        self.assertFalse(a.step(Step.RETURN_ACK,Effect.LOST_AFTER))
        self.assertIs(relation(p,Read(ReadKind.BYTES,p.proposed)),Relation.NEW)
        self.assertFalse(a.acknowledged)
        with self.assertRaises(InvalidIntent):
            a.step(Step.RETURN_ACK,Effect.ACK)
