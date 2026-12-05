"""Pure parser/oracle for pinned etcdctl 3.6.17 endpoint-status evidence.

Status is a local maintenance diagnostic, NOT a linearizable KV read.
A trusted lab supervisor owns endpoints, processes and TLS credentials.
"""
from dataclasses import dataclass
import json

from etcd_witness import unique
from intent_model import InvalidIntent
from recovery_proposal import require

RELEASE="3.6.17"


def number(value, maximum=(1<<64)-1):
    require(type(value) is int and 0<value<=maximum,"invalid status counter")
    return value


@dataclass(frozen=True)
class Member:
    endpoint: str
    cluster: int
    member: int
    leader: int
    term: int
    revision: int
    committed: int
    applied: int


def parse_status(raw,endpoints):
    require(type(raw) is bytes and 0<len(raw)<=65536 and type(endpoints) is tuple
            and len(endpoints) in (2,3) and len(set(endpoints))==len(endpoints),
            "invalid status extent or endpoints")
    try:
        values=json.loads(raw,object_pairs_hook=unique)
    except (ValueError,UnicodeError,RecursionError) as exc:
        raise InvalidIntent("invalid endpoint status JSON") from exc
    require(type(values) is list and len(values)==len(endpoints),"missing endpoint status")
    result={}
    for row in values:
        require(type(row) is dict and set(row)=={"Endpoint","Status"} and
                type(row["Endpoint"]) is str and row["Endpoint"] in endpoints and
                row["Endpoint"] not in result and type(row["Status"]) is dict,
                "unexpected endpoint status")
        endpoint,s=row["Endpoint"],row["Status"]
        h=s.get("header")
        require(type(h) is dict and s.get("version")==RELEASE and
                s.get("isLearner",False) is False and s.get("errors",[])==[],
                "unhealthy or nonvoting endpoint")
        m=Member(endpoint,number(h.get("cluster_id")),number(h.get("member_id")),
                 number(s.get("leader")),number(s.get("raftTerm")),
                 number(h.get("revision"),(1<<63)-1),
                 number(s.get("raftIndex")),number(s.get("raftAppliedIndex")))
        require(m.applied<=m.committed and number(h.get("raft_term"))==m.term,
                "inconsistent raft status")
        result[endpoint]=m
    return tuple(result[e] for e in endpoints)


def agreement(rows, *, revision, prior=None, removed=None):
    """Require unanimous observed leadership among explicitly live voters.

    prior is the preceding full/survivor sample. With removed, require exact
    surviving identities and a strictly newer term with a different leader.
    Otherwise preserve identities, leader and term. This is a bounded sample,
    not proof of continuous leadership between observations.
    """
    require(type(rows) is tuple and len(rows) in (2,3) and
            all(type(m) is Member for m in rows),"invalid status sample")
    first=rows[0]
    require(len({m.endpoint for m in rows})==len(rows) and
            len({m.member for m in rows})==len(rows) and
            first.leader in {m.member for m in rows} and
            all((m.cluster,m.leader,m.term,m.revision)==
                (first.cluster,first.leader,first.term,revision) for m in rows),
            "voters disagree on current leader, term or revision")
    if prior is None:
        require(removed is None and len(rows)==3,"initial three voters required")
        return first.leader
    require(type(prior) is tuple and len(prior) in (2,3) and
            all(type(m) is Member for m in prior),"invalid previous status sample")
    old={m.endpoint:m for m in prior}
    current={m.endpoint:m for m in rows}
    previous=prior[0]
    require(first.cluster==previous.cluster and
            all(e in old and m.member==old[e].member and m.committed>=old[e].committed
                and m.applied>=old[e].applied and m.revision>=old[e].revision
                for e,m in current.items()),"member identity or progress regressed")
    if removed is None:
        require(set(current)==set(old) and
                (first.leader,first.term)==(previous.leader,previous.term),
                "unexpected election or membership change")
    else:
        require(len(prior)==3 and len(rows)==2 and removed in old and
                old[removed].member==previous.leader and
                set(current)==set(old)-{removed} and first.leader!=previous.leader and
                first.term>previous.term,"not a newer surviving leader")
    return first.leader
