from dataclasses import asdict, replace
from pathlib import Path
import tempfile
import subprocess
import unittest

from external_anchor import Record, ZERO
from intent_model import InvalidIntent
from quorum_witness import (Policy, provision, vote_body, sign_vote, verify_vote, certificate)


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


if __name__=="__main__":
    unittest.main()
