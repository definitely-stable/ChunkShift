import json
import unittest

from etcd_failover import Member
from etcd_majority_loss import unavailable,isolated_status
from intent_model import InvalidIntent

ENDPOINT="https://127.0.0.1:12345"
PRIOR=Member(ENDPOINT,11,22,22,2,19,40,40)


def status():
    return [{"Endpoint":ENDPOINT,"Status":{"header":{"cluster_id":11,
        "member_id":22,"revision":19,"raft_term":2},"version":"3.6.17",
        "raftTerm":2,"raftIndex":40,"raftAppliedIndex":40,
        "errors":["etcdserver: no leader"]}}]


class MajorityLossTests(unittest.TestCase):
    def test_live_isolated_identity(self):
        def parse(rows):
            return isolated_status(json.dumps(rows).encode(),PRIOR)
        self.assertEqual(parse(status())["leader"],0)
        for mutation in ({"leader":22},{"leader":False},{"isLearner":True},
                         {"version":"3.6.16"},{"errors":["alarm"]},
                         {"raftAppliedIndex":39},{"raftAppliedIndex":41},
                         {"raftTerm":1},{"header":{"cluster_id":11,"member_id":23,
                           "revision":19,"raft_term":2}},
                         {"header":{"cluster_id":11,"member_id":22,
                           "revision":20,"raft_term":2}}):
            rows=status();rows[0]["Status"].update(mutation)
            with self.subTest(mutation=mutation),self.assertRaises(InvalidIntent):
                parse(rows)
        for raw in (b"[]",b"{}",b"",b" "*65537,
                    b'[{"Endpoint":1,"Endpoint":2}]'):
            with self.assertRaises(InvalidIntent):
                isolated_status(raw,PRIOR)
        rows=status();rows[0]["Endpoint"]="https://127.0.0.1:1"
        with self.assertRaises(InvalidIntent):
            parse(rows)

    def test_consensus_refusal_not_compare_false(self):
        for path in ("/v3/kv/range","/v3/kv/txn"):
            req={"test":"expected exact request"}
            event=dict(path=path,request=req,status=503,response=json.dumps(
                dict(code=14,message="etcdserver: no leader")))
            self.assertEqual(unavailable([event],path,req),
                "UNKNOWN" if path.endswith("txn") else "UNAVAILABLE")
            deadline=dict(event,status=504,response='{"code":4,"message":"context deadline exceeded"}')
            self.assertEqual(unavailable([deadline],path,req),
                "UNKNOWN" if path.endswith("txn") else "UNAVAILABLE")
            for mutation in (dict(status=503,response=deadline["response"]),
                dict(status=504,response=event["response"]),
                dict(status=504,response='{"code":4,"message":"foreign"}'),
                dict(status=200,response='{"succeeded":false}'),
                dict(status=None,response=None,error="TimeoutError"),
                dict(status=403),dict(response='{"code":14,"message":"foreign"}'),
                dict(response='{"code":true,"message":"etcdserver: no leader"}'),
                dict(response='{"code":14,"code":14,"message":"etcdserver: no leader"}'),
                dict(response='{"code":14,"message":"etcdserver: no leader","succeeded":true}'),
                dict(request={}),dict(path="/v3/kv/other")):
                with self.subTest(mutation=mutation),self.assertRaises(InvalidIntent):
                    unavailable([dict(event,**mutation)],path,req)
            for events in ([],[event,event]):
                with self.assertRaises(InvalidIntent):
                    unavailable(events,path,req)
