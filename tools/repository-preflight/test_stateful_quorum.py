from dataclasses import replace
from itertools import combinations, product
import unittest

from stateful_quorum import Group, challenge, certificate, Entry
from transparency_verifier import Checkpoint


class StatefulQuorumTests(unittest.TestCase):
    def setUp(self):
        self.group=Group("11"*32,"22"*32,("33"*32,"44"*32,"55"*32,"66"*32))
        self.cp=Checkpoint(self.group.scope,3,bytes.fromhex("77"*32))
        self.session="88"*32

    def test_strict_group(self):
        for members in (self.group.members[:3],list(self.group.members),
                        ("33"*32,)*4,("22"*32,)+self.group.members[1:]):
            with self.assertRaises(ValueError):
                Group(self.group.scope,self.group.log,members)
        for member in (True,1.0,-1,4):
            with self.assertRaises(ValueError):
                challenge(self.group,self.session,self.cp,member)

    def test_collection_binding(self):
        baseline=challenge(self.group,self.session,self.cp,0)
        changes=(challenge(self.group,"99"*32,self.cp,0),
                 challenge(self.group,self.session,self.cp,1),
                 challenge(self.group,self.session,replace(self.cp,size=4),0),
                 challenge(self.group,self.session,replace(self.cp,root=bytes(32)),0),
                 challenge(replace(self.group,members=self.group.members[::-1]),
                           self.session,self.cp,0))
        self.assertEqual(len(set(changes+(baseline,))),6)
        with self.assertRaises(ValueError):
            challenge(self.group,self.session,replace(self.cp,scope="ab"*32),0)
        with self.assertRaises(ValueError):
            challenge(self.group,"00"*32,self.cp,0)

    def test_threshold_extent(self):
        for entries in ((),(Entry(0,b"",b""),)*2, (Entry(0,b"",b""),)*5, []):
            with self.assertRaises(ValueError):
                certificate(self.group,None,(None,)*4,self.session,self.cp,entries)

    def test_availability_is_not_distinct_certificate_count(self):
        for size in range(5):
            for pool in combinations(range(4),size):
                valid=[]
                for mask in product((False,True),repeat=4):
                    selected=tuple(i for i in pool if mask[i])
                    if len(selected)>=3:
                        valid.append(selected)
                self.assertEqual(len(valid),(0,0,0,2,5)[size])
                self.assertEqual(len(set(valid)),(0,0,0,1,5)[size])


if __name__=="__main__":
    unittest.main()
