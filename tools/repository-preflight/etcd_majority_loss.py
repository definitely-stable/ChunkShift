"""Strict diagnostic-only oracle for the pinned etcd majority-loss experiment."""
from etcd_failover import RELEASE,number
from etcd_witness import decode
from intent_model import InvalidIntent
from recovery_proposal import require
import json

UNAVAILABLE=frozenset(("etcdserver: no leader","etcdserver: request timed out",
    "etcdserver: request timed out, possibly due to previous leader failure",
    "etcdserver: leader changed"))


def unavailable(events, path, request):
    """Only explicit consensus-related gateway errors, not a local exception.
    An unavailable transaction has UNKNOWN outcome, never compare-false.
    """
    require(type(events) is list and len(events)==1,"one actual request required")
    e=events[0]
    require(type(e) is dict and set(e)=={"path","request","response","status"} and
            e["path"]==path and e["request"]==request and type(e["status"]) is int and
            e["status"] in (503,504) and type(e["response"]) is str,
            "not explicit gateway unavailability")
    reply=decode(e["response"].encode("utf-8"))
    require({"code","message"}<=set(reply)<={"code","message","details"} and
            type(reply["code"]) is int and type(reply["message"]) is str and
            reply.get("details",[])==[],"not an admitted consensus error")
    # Real v3.6.17 gateway may return an explicit deadline response
    # (observed on ARM64 Txn). Never confuse it with local socket timeout
    # or a successful compare-false reply. The live/no-quorum prerequisites
    # are established separately by the supervisor and status evidence.
    require((e["status"]==503 and reply["code"]==14 and reply["message"] in UNAVAILABLE)
            or (e["status"]==504 and reply["code"]==4 and
                reply["message"]=="context deadline exceeded"),
            "not an admitted consensus error")
    return "UNKNOWN" if path=="/v3/kv/txn" else "UNAVAILABLE"


def isolated_status(raw, prior):
    """One local maintenance sample. Never a source of a trusted seal."""
    require(type(raw) is bytes and 0<len(raw)<=65536,"invalid status extent")
    try:
        from etcd_witness import unique
        rows=json.loads(raw,object_pairs_hook=unique)
    except (ValueError,UnicodeError,RecursionError) as exc:
        raise InvalidIntent("invalid status JSON") from exc
    require(type(rows) is list and len(rows)==1 and type(rows[0]) is dict and
            set(rows[0])=={"Endpoint","Status"} and rows[0]["Endpoint"]==prior.endpoint and
            type(rows[0]["Status"]) is dict,"foreign survivor status")
    s=rows[0]["Status"];h=s.get("header")
    require(type(h) is dict and s.get("version")==RELEASE and
            s.get("isLearner",False) is False and
            s.get("errors",[]) in ([],["etcdserver: no leader"]) and
            type(s.get("leader",0)) is int and s.get("leader",0)==0,
            "survivor has not lost leadership or is unhealthy")
    term=number(s.get("raftTerm"));committed=number(s.get("raftIndex"))
    applied=number(s.get("raftAppliedIndex"))
    require(number(h.get("cluster_id"))==prior.cluster and
            number(h.get("member_id"))==prior.member and
            number(h.get("revision"),(1<<63)-1)==prior.revision and
            number(h.get("raft_term"))==term and term>=prior.term and
            prior.committed<=committed and prior.applied<=applied<=committed,
            "survivor identity, revision or raft progress differs")
    return dict(cluster=prior.cluster,member=prior.member,leader=0,term=term,
                revision=prior.revision,committed=committed,applied=applied)
