from dataclasses import replace
import json
import unittest

from etcd_failover import agreement,parse_status
from intent_model import InvalidIntent


ENDPOINTS=tuple("https://127.0.0.1:"+str(2380+i) for i in range(3))


def batch(endpoints=ENDPOINTS,leader=101,term=2,revision=19):
    return [{"Endpoint":e,"Status":{"header":{"cluster_id":9,
                "member_id":101+ENDPOINTS.index(e),"raft_term":term,"revision":revision},
                "version":"3.6.17","leader":leader,"raftTerm":term,
                "raftIndex":50+term,"raftAppliedIndex":50+term}} for e in endpoints]


def decode(rows,endpoints=ENDPOINTS):
    return parse_status(json.dumps(rows).encode("ascii"),endpoints)


class EtcdFailoverTests(unittest.TestCase):
    def test_exact_surviving_election(self):
        before=decode(batch())
        self.assertEqual(agreement(before,revision=19),101)
        survivors=ENDPOINTS[1:]
        after=decode(batch(survivors,102,3,19),survivors)
        self.assertEqual(agreement(after,revision=19,prior=before,removed=ENDPOINTS[0]),102)
        final=decode(batch(survivors,102,3,25),survivors)
        self.assertEqual(agreement(final,revision=25,prior=after),102)
        for mutant in (replace(after[0],member=104),replace(after[0],cluster=10),
                       replace(after[0],term=2),replace(after[0],revision=18),
                       replace(after[0],applied=1),replace(after[0],leader=101),
                       replace(after[0],endpoint=ENDPOINTS[0])):
            with self.subTest(mutant=mutant),self.assertRaises(InvalidIntent):
                agreement((mutant,after[1]),revision=19,prior=before,removed=ENDPOINTS[0])
        unchanged=tuple(replace(x,term=2) for x in after)
        with self.assertRaises(InvalidIntent):
            agreement(unchanged,revision=19,prior=before,removed=ENDPOINTS[0])
        with self.assertRaises(InvalidIntent):
            agreement(after,revision=19,prior=before,removed=ENDPOINTS[1])
        with self.assertRaises(InvalidIntent):
            agreement(after,revision=19,prior=before)

    def test_status_admission_negative(self):
        for mutation in ({"version":"3.6.16"},{"leader":0},{"isLearner":True},
                         {"errors":["alarm"]},{"raftTerm":True},{"raftIndex":1},
                         {"raftAppliedIndex":0},{"header":{}},
                         {"header":{"cluster_id":9,"member_id":101,"raft_term":2,
                                    "revision":"19"}}):
            rows=batch()
            rows[0]["Status"].update(mutation)
            with self.subTest(mutation=mutation),self.assertRaises(InvalidIntent):
                decode(rows)
        for rows in (batch()[:-1],batch()+batch()[:1],
                     [batch()[1],*batch()[1:]]):
            with self.assertRaises(InvalidIntent):
                decode(rows)
        for raw in (b"",b"{}",b"[]",b" "*65537,
                    b'[{"Endpoint":1,"Endpoint":2}]'):
            with self.assertRaises(InvalidIntent):
                parse_status(raw,ENDPOINTS)
