from dataclasses import replace
from hashlib import sha256
import json
import unittest

from transparency_tree import root, consistency
from transparency_oracle import tree, proof
from transparency_verifier import (Checkpoint, InvalidProof, as_wire, request,
                                   verify_request, wire, MAX_WIRE)


class TransparencyTests(unittest.TestCase):
    def setUp(self):
        self.scope = "12"*32
        self.leaves = tuple(sha256(bytes([i])).digest() for i in range(32))

    def cp(self, n):
        return Checkpoint(self.scope,n,root(self.scope,self.leaves[:n]))

    def test_all_small_pairs(self):
        for n in range(1,33):
            oracle = tree(self.scope,self.leaves[:n])
            new = self.cp(n)
            self.assertEqual(new.root,oracle.digest)
            for m in range(1,n+1):
                old = self.cp(m)
                path = consistency(self.scope,self.leaves[:n],m)
                self.assertEqual(path,proof(oracle,m))
                verify_request(old,request(old,new,path))

    def test_mutations(self):
        old,new = self.cp(7),self.cp(19)
        path = consistency(self.scope,self.leaves[:19],7)
        for i,node in enumerate(path):
            bad = path[:i]+(bytes([node[0]^1])+node[1:],)+path[i+1:]
            with self.assertRaises(InvalidProof):
                verify_request(old,request(old,new,bad))
        for bad in (path[:-1],path+(bytes(32),),tuple(reversed(path))):
            with self.assertRaises(InvalidProof):
                verify_request(old,request(old,new,bad))
        for changed in (replace(new,root=bytes(32)),replace(new,scope="34"*32)):
            with self.assertRaises(InvalidProof):
                verify_request(old,request(old,changed,path))
        for changed in (self.cp(6),replace(old,root=bytes(32)),replace(old,scope="34"*32)):
            with self.assertRaises(InvalidProof):
                verify_request(changed,request(old,new,path))

    def test_strict_wire(self):
        old,new = self.cp(1),self.cp(2)
        raw = request(old,new,consistency(self.scope,self.leaves[:2],1))
        for name,value in (("size",True),("size",1.0),("size",0),("size",129),
                           ("root",old.root.hex().upper()),("scope","00"*32)):
            body = json.loads(raw)
            body["old"][name] = value
            with self.assertRaises(InvalidProof):
                verify_request(old,wire(body))
        for malformed in (raw+b" ",b" "*MAX_WIRE+b"x",b"{",b"\xff",b"[]",
                          b'{"old":null,'+raw[1:]):
            with self.assertRaises(InvalidProof):
                verify_request(old,malformed)

    def test_equal_fork_rollback_and_joint_rollback_nonclaim(self):
        old,new = self.cp(8),self.cp(16)
        verify_request(new,request(new,new,()))
        with self.assertRaises(InvalidProof):
            verify_request(new,request(new,replace(new,root=bytes(32)),()))
        with self.assertRaises(InvalidProof):
            verify_request(new,request(new,old,()))
        # After BOTH trusted floor and candidate history roll back, proof
        # validity cannot identify the previously observed newer checkpoint.
        earlier = self.cp(4)
        verify_request(earlier,request(earlier,old,consistency(self.scope,self.leaves[:8],4)))
        with self.assertRaises(InvalidProof):
            verify_request(new,request(earlier,old,consistency(self.scope,self.leaves[:8],4)))

    def test_candidate_size_not_authenticated_by_consistency(self):
        old,actual_three,actual_four = self.cp(1),self.cp(3),self.cp(4)
        path = consistency(self.scope,self.leaves[:3],1)
        claimed_four = replace(actual_three,size=4)
        self.assertNotEqual(claimed_four.root,actual_four.root)
        verify_request(old,request(old,actual_three,path))
        # Deliberate nonclaim, not an RFC verifier failure.
        verify_request(old,request(old,claimed_four,path))

    def test_matching_but_wrong_trusted_root(self):
        old,new = self.cp(7),self.cp(19)
        wrong = replace(old,root=bytes(32))
        path = consistency(self.scope,self.leaves[:19],7)
        with self.assertRaises(InvalidProof):
            verify_request(wrong,request(wrong,new,path))


if __name__ == "__main__":
    unittest.main()
