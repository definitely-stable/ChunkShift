from dataclasses import asdict, replace
from pathlib import Path
import tempfile
import subprocess
import unittest
from unittest.mock import patch
from copy import deepcopy

from checkpoint_provider import wire
from external_anchor import Record, ZERO, signature
from intent_model import InvalidIntent
from quorum_witness import (Policy, provision, vote_body, sign_vote, verify_vote, certificate,
                            VOTE_DOMAIN)


class QuorumTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root=Path(self.temp.name)
        self.private=tuple(root/f"{i}.key" for i in range(4))
        self.public=tuple(root/f"{i}.pem" for i in range(4))
        for key,pub in zip(self.private,self.public):
            subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",str(key)],
                           check=True,capture_output=True,timeout=10)
            subprocess.run(["openssl","pkey","-in",str(key),"-pubout","-out",str(pub)],
                           check=True,capture_output=True,timeout=10)
        self.record=Record("11"*32,"22"*32,"33"*32,"44"*32,1,1,"55"*32,ZERO)
        self.policy=provision(self.public,self.record.cluster)
        self.challenge="66"*32
        self.votes=[sign_vote(self.private[i],self.policy,i,self.record,self.challenge)
                    for i in range(4)]

    def test_exact_threshold(self):
        self.assertEqual(certificate(self.policy,self.public,self.record,self.challenge,self.votes),
                         (0,1,2,3))
        self.assertEqual(certificate(self.policy,self.public,self.record,self.challenge,self.votes[1:]),
                         (1,2,3))
        for votes in (self.votes[:2], [self.votes[0]]*3, self.votes+[self.votes[0]]):
            with self.assertRaises(InvalidIntent):
                certificate(self.policy,self.public,self.record,self.challenge,votes)

    def test_binding(self):
        for record,challenge in ((replace(self.record,commitment="77"*32),self.challenge),
                                 (self.record,"88"*32)):
            with self.assertRaises(InvalidIntent):
                certificate(self.policy,self.public,record,challenge,self.votes)
        with self.assertRaises(InvalidIntent):
            certificate(self.policy,self.public[::-1],self.record,self.challenge,self.votes)
        bad=dict(self.votes[3],signature="00"*64)
        with self.assertRaises(InvalidIntent):
            certificate(self.policy,self.public,self.record,self.challenge,self.votes[:3]+[bad])
        with self.assertRaises(InvalidIntent):
            provision((self.public[0],)*4,self.record.cluster)

    def test_shape(self):
        for member in (True,-1,4):
            with self.assertRaises(InvalidIntent):
                vote_body(self.policy,member,self.record,self.challenge)
        with self.assertRaises(InvalidIntent):
            Policy((self.policy.members[0],)*4,self.record.cluster)
        with self.assertRaises(InvalidIntent):
            verify_vote(self.policy,self.public,self.record,self.challenge,
                        dict(self.votes[0],extra=True))

    def test_signed_nested_type_confusion(self):
        # The malicious variants have genuine signatures from a pinned signer.
        # Old Python dict equality accepts each variant.
        for field in ("generation","fence"):
            for value in (True,1.0):
                with self.subTest(field=field,value=value,value_type=type(value)):
                    body=deepcopy(self.votes[0]["body"])
                    body["record"][field]=value
                    self.assertEqual(body,self.votes[0]["body"])
                    self.assertNotEqual(wire(body),wire(self.votes[0]["body"]))
                    sig=signature(self.private[0],VOTE_DOMAIN+wire(body))
                    signature(self.public[0],VOTE_DOMAIN+wire(body),sig)
                    forged=dict(body=body,signature=sig.hex())
                    with self.assertRaises(InvalidIntent):
                        certificate(self.policy,self.public,self.record,self.challenge,
                                    [forged,*self.votes[1:3]])

    def test_pinned_key_snapshot_survives_path_replacement(self):
        # Replace the caller path precisely when signature verification starts.
        # A vote signed by the substitute key must not gain the pinned identity.
        substitute=sign_vote(self.private[1],self.policy,0,self.record,self.challenge)
        original=self.public[0].read_bytes()
        replacement=self.public[1].read_bytes()
        def replace_then_verify(key,message,sig):
            self.public[0].write_bytes(replacement)
            return signature(key,message,sig)
        with patch("quorum_witness.signature",side_effect=replace_then_verify):
            with self.assertRaises(InvalidIntent):
                verify_vote(self.policy,self.public,self.record,self.challenge,substitute)
        self.public[0].write_bytes(original)
        with patch("quorum_witness.signature",side_effect=replace_then_verify):
            self.assertEqual(verify_vote(self.policy,self.public,self.record,
                                         self.challenge,self.votes[0]),0)
        # Later verification sees the replacement and rejects the unpinned key.
        with self.assertRaises(InvalidIntent):
            verify_vote(self.policy,self.public,self.record,self.challenge,self.votes[0])


if __name__=="__main__":
    unittest.main()
