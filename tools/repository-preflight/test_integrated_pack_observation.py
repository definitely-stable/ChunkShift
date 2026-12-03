"""Modeled receipts, deliberately not claims of physical RawPackReader validation."""
from dataclasses import replace
import hashlib
import itertools
import struct
import unittest

from anchor_framing import Identity, Record as AnchorRecord, encode
from anchor_storage_model import Read, ReadKind
from intent_framing import encode_history, encode_frame
from intent_model import Binding, InvalidIntent, Kind, Record
from reconciliation_observation import Observation
from integrated_pack_observation import (Descriptor, MAX_PACK_BYTES, PackRead,
                                        Verification, Verdict, observe)


def modeled_bytes(pack_id, suite=2, marker=0):
    # Synthetic P0 header + opaque remainder. Full-verifier success is
    # explicitly assumed, not obtained from these synthetic bytes.
    return (b"CSRAWPK0"+struct.pack("<HHHH",1,64,suite,0)+bytes.fromhex(pack_id)+
            bytes(16)+bytes([marker])*172)


def descriptor(data,suite=2):
    return Descriptor(data[16:48].hex(),hashlib.sha256(data).hexdigest(),len(data),suite,1)


class IntegratedPackObservationTests(unittest.TestCase):
    def setUp(self):
        self.identity=Identity(bytes.fromhex("cd"*32),bytes.fromhex("ab"*32))
        self.raw=modeled_bytes("02"*32)
        self.desc=descriptor(self.raw)
        self.binding=Binding("01"*32,self.desc.pack_id,self.desc.digest,self.desc.length)
        self.intent=Record(Kind.INTENT,self.binding)
        self.prepared=Record(Kind.PREPARED,self.binding)
        self.missing=Read(ReadKind.MISSING)
        self.unavailable=Read(ReadKind.UNAVAILABLE)
        self.absent=PackRead(self.missing,Verification.NOT_ATTEMPTED,None,False)
        self.unreadable=PackRead(self.unavailable,Verification.NOT_ATTEMPTED,None,False)
        self.exact=PackRead(Read(ReadKind.BYTES,self.raw),Verification.VERIFIED,self.desc,True)
        self.unowned=replace(self.exact,owned=False)
        self.rejected=PackRead(self.exact.read,Verification.REJECTED,None,True)
        self.unverified=PackRead(self.exact.read,Verification.NOT_ATTEMPTED,None,True)
        self.histories=[(),(self.intent,),(self.intent,self.prepared)]

    def pair(self,records):
        data,anchor=encode_history(self.identity.ledger,records)
        return Read(ReadKind.BYTES,encode(AnchorRecord(self.identity,anchor))),Read(ReadKind.BYTES,data)

    def check(self,records,pack,want,*,expected=None,stable=True):
        a,l=self.pair(records)
        r=observe(self.identity,a,l,self.missing,self.binding if expected is None else expected,
                  pack,stable_exclusive=stable)
        self.assertIs(r.pair,Observation.EXACT_OBSERVED_ONLY if stable else Observation.UNSTABLE)
        self.assertIs(r.verdict,want)
        self.assertEqual(r.authority,"NONE")

    def test_candidate_matrix(self):
        packs=(self.absent,self.exact,self.unowned,self.unreadable,self.rejected,self.unverified)
        expected=((Verdict.NO_INTENT_OBSERVED,Verdict.UNREGISTERED_PACK),
                  (Verdict.INTENT_PACK_ABSENT,Verdict.INTENT_PACK_EXACT),
                  (Verdict.PREPARED_PACK_MISSING,Verdict.PREPARED_PACK_EXACT_REVIEW))
        common=(Verdict.PACK_UNOWNED,Verdict.PACK_UNAVAILABLE,Verdict.PACK_INVALID,Verdict.PACK_UNVERIFIED)
        for history,verdicts in zip(self.histories,expected):
            for pack,want in zip(packs,verdicts+common):
                self.check(history,pack,want)

    def test_pair_precedence(self):
        pairs=[self.pair(h) for h in self.histories]
        for (i,(a,_)),(j,(_,l)) in itertools.product(enumerate(pairs),repeat=2):
            for p in (self.absent,self.exact,self.rejected):
                for stable in (False,True):
                    r=observe(self.identity,a,l,self.missing,self.binding,p,stable_exclusive=stable)
                    if i!=j or not stable:
                        self.assertIs(r.verdict,Verdict.PAIR_NOT_EXACT)
                    self.assertEqual(r.authority,"NONE")
        a,l=pairs[2]
        for x,y,t in ((self.missing,l,self.missing),(a,self.missing,self.missing),
                       (a,l,self.unavailable),(a,l,a),(self.unavailable,l,self.missing),
                       (Read(ReadKind.BYTES,b"bad"),l,self.missing),
                       (a,Read(ReadKind.BYTES,l.data[:-1]),self.missing)):
            r=observe(self.identity,x,y,t,self.binding,self.exact,stable_exclusive=True)
            self.assertIs(r.verdict,Verdict.PAIR_NOT_EXACT)

    def test_conflicting_transaction_pack_and_binding(self):
        for other in (replace(self.binding,transaction="11"*32),
                      replace(self.binding,pack="22"*32),
                      replace(self.binding,digest="33"*32),
                      replace(self.binding,length=self.binding.length+1)):
            for p in (self.absent,self.exact,self.unreadable):
                self.check((Record(Kind.INTENT,other),),p,Verdict.BINDING_CONFLICT)
        other=Binding("11"*32,"22"*32,"33"*32,123)
        self.check((Record(Kind.INTENT,other),),self.exact,Verdict.UNREGISTERED_PACK)

    def test_actual_bytes_must_match_receipt(self):
        for offset in range(len(self.raw)):
            bad=bytearray(self.raw)
            bad[offset]^=1
            self.check(self.histories[2],replace(self.exact,read=Read(ReadKind.BYTES,bytes(bad))),
                       Verdict.PACK_MISMATCH)
        for raw in (self.raw[:-1],self.raw+b"x",b""):
            self.check(self.histories[2],replace(self.exact,read=Read(ReadKind.BYTES,raw)),
                       Verdict.PACK_MISMATCH)
        for desc in (replace(self.desc,pack_id="22"*32),replace(self.desc,digest="33"*32),
                     replace(self.desc,length=self.desc.length+1),replace(self.desc,suite=1)):
            self.check(self.histories[2],replace(self.exact,descriptor=desc),Verdict.PACK_MISMATCH)

    def test_self_consistent_wrong_candidate_and_suites(self):
        for raw,suite in ((modeled_bytes("22"*32),2),(modeled_bytes("02"*32,marker=1),2),
                          (modeled_bytes("02"*32,1),1)):
            desc=descriptor(raw,suite)
            pack=PackRead(Read(ReadKind.BYTES,raw),Verification.VERIFIED,desc,True)
            self.check(self.histories[2],pack,Verdict.PACK_MISMATCH)
            binding=Binding(self.binding.transaction,desc.pack_id,desc.digest,desc.length)
            history=(Record(Kind.INTENT,binding),Record(Kind.PREPARED,binding))
            self.check(history,pack,Verdict.PREPARED_PACK_EXACT_REVIEW,expected=binding)
            # Even exact hash/length/id is not full reader success.
            self.check(history,PackRead(pack.read,Verification.REJECTED,None,True),
                       Verdict.PACK_INVALID,expected=binding)

    def test_expected_pack_id_only_mismatch(self):
        wrong=replace(self.binding,pack="22"*32)
        self.check((Record(Kind.INTENT,wrong),Record(Kind.PREPARED,wrong)),
                   self.exact,Verdict.PACK_MISMATCH,expected=wrong)

    def test_bounds_and_invalid_receipts(self):
        self.check(self.histories[2],PackRead(Read(ReadKind.BYTES,bytes(MAX_PACK_BYTES+1)),
                   Verification.NOT_ATTEMPTED,None,True),Verdict.PACK_LIMIT_EXCEEDED)
        for args in ((self.missing,Verification.VERIFIED,self.desc,False),
                     (self.unavailable,Verification.REJECTED,None,False),
                     (self.missing,Verification.NOT_ATTEMPTED,None,True),
                     (self.exact.read,Verification.VERIFIED,None,True),
                     (self.exact.read,Verification.REJECTED,self.desc,True),
                     (self.exact.read,Verification.NOT_ATTEMPTED,None,1)):
            with self.assertRaises(InvalidIntent):
                PackRead(*args)
        for kwargs in (dict(length=MAX_PACK_BYTES+1),dict(suite=True),dict(frames=0),
                       dict(pack_id="x"),dict(digest="AB"*32)):
            with self.assertRaises(InvalidIntent):
                replace(self.desc,**kwargs)
        with self.assertRaises(InvalidIntent):
            self.check((),self.absent,Verdict.NO_INTENT_OBSERVED,expected=Binding("x","y","z",1))

    def test_joint_rollback_never_grants_authority(self):
        for history,want in zip(self.histories,(Verdict.UNREGISTERED_PACK,Verdict.INTENT_PACK_EXACT,
                                                 Verdict.PREPARED_PACK_EXACT_REVIEW)):
            self.check(history,self.exact,want)
        self.check(self.histories[2],self.exact,Verdict.PAIR_NOT_EXACT,stable=False)
