from dataclasses import replace
from itertools import combinations
import unittest

from external_anchor import Record, ZERO, transition, record_digest, parse_log, quorum_bounds
from checkpoint_provider import wire
from dataclasses import asdict
from intent_model import InvalidIntent


class ExternalAnchorTests(unittest.TestCase):
    def setUp(self):
        self.old = Record("11"*32,"22"*32,"33"*32,"44"*32,1,1,"55"*32,ZERO)
        self.new = replace(self.old,generation=2,fence=2,commitment="66"*32,
                           previous=record_digest(self.old))

    def test_chain(self):
        raw = wire(asdict(self.old))+b"\n"+wire(asdict(self.new))+b"\n"
        self.assertEqual(parse_log(raw),[self.old,self.new])
        for bad in (raw[:-1],raw+b"\n",wire(asdict(self.new))+b"\n",
                    raw+wire(asdict(self.new))+b"\n",raw.replace(b'"fence":2',b'"fence":1')):
            with self.assertRaises(InvalidIntent):
                parse_log(bad)

    def test_transition(self):
        transition(None,self.old)
        transition(self.old,self.new)
        for field,value in (("cluster","77"*32),("repository","77"*32),("ledger","77"*32),
                            ("domain","77"*32),("generation",3),("fence",1),
                            ("commitment",self.old.commitment),("previous",ZERO)):
            with self.subTest(field=field),self.assertRaises(InvalidIntent):
                transition(self.old,replace(self.new,**{field:value}))
        with self.assertRaises(InvalidIntent):
            replace(self.old,fence=True)

    def test_quorum_intersection_exhaustive(self):
        for n in range(1,9):
            for q in range(1,n+1):
                sets = [set(x) for x in combinations(range(n),q)]
                smallest = min(len(a&b) for a in sets for b in sets)
                for f in range(n):
                    self.assertEqual(quorum_bounds(n,q,f),
                        dict(safety=smallest>f,availability=n-f>=q))
        self.assertEqual(quorum_bounds(3,2,1),dict(safety=False,availability=True))
        self.assertEqual(quorum_bounds(4,3,1),dict(safety=True,availability=True))


if __name__ == "__main__":
    unittest.main()
