"""Client-side bounded composition of accepted stateful witness receipts.

No network, consensus, freshness, group enrollment, or production authority.
"""
from dataclasses import dataclass
from hashlib import sha256

from stateful_witness import (Policy, authenticate, check_receipt, cp, decode_request,
                              need, parse, wire)
from transparency_verifier import Checkpoint, as_wire, hex_digest, verify

N, Q = 4, 3
POLICY_DOMAIN = b"ChunkShift.StatefulQuorumPolicyLab.v1\0"
SESSION_DOMAIN = b"ChunkShift.StatefulQuorumSessionLab.v1\0"


@dataclass(frozen=True)
class Group:
    scope: str
    log: str
    members: tuple

    def __post_init__(self):
        need(type(self.members) is tuple and len(self.members)==N,
             "invalid membership extent")
        need(all(hex_digest(x)!=bytes(32) for x in (self.scope,self.log)+self.members)
             and len(set(self.members+(self.log,)))==N+1, "invalid member pins")

    @property
    def digest(self):
        return sha256(POLICY_DOMAIN+wire(dict(scope=self.scope,log=self.log,
                       members=self.members,threshold=Q))).hexdigest()

    def local(self, member):
        need(type(member) is int and 0<=member<N,"invalid member")
        return Policy(self.scope,self.log,self.members[member])


def challenge(group, session, candidate, member):
    need(type(group) is Group and type(candidate) is Checkpoint and
         candidate.scope==group.scope and hex_digest(session)!=bytes(32),
         "invalid collection context")
    group.local(member)
    return sha256(SESSION_DOMAIN+wire(dict(policy=group.digest,session=session,
                     checkpoint=as_wire(candidate),member=member))).hexdigest()


@dataclass(frozen=True)
class Entry:
    member: int
    request: bytes
    receipt: bytes


def verify_entry(group, log_public, publics, session, candidate, entry):
    need(type(entry) is Entry and type(publics) is tuple and len(publics)==N,
         "invalid receipt inventory")
    local=group.local(entry.member)
    req=decode_request(entry.request)
    need(req["op"]=="admit" and req["challenge"]==
         challenge(group,session,candidate,entry.member),"collection binding differs")
    new=authenticate(local,log_public,req["candidate"])
    need(new==candidate,"candidate differs")
    old=cp(req["expected"])
    revision=req["revision"]
    need(revision<old.size,"invalid prior revision")
    verify(old,new,tuple(hex_digest(x) for x in req["proof"]))
    status="unchanged" if old==new else "admitted"
    next_revision=revision+(status=="admitted")
    # Revision is local, never compared across signers. Verify exact expected
    # bytes, not a status or checkpoint chosen by the receipt itself.
    response=parse(entry.receipt)
    check_receipt(local,publics[entry.member],entry.request,response,
                  dict(checkpoint=as_wire(candidate),revision=next_revision),status)
    return entry.member


def certificate(group, log_public, publics, session, candidate, entries):
    need(type(group) is Group and type(entries) is tuple and Q<=len(entries)<=N,
         "insufficient or excessive quorum")
    need(type(publics) is tuple and len(publics)==N,"invalid public inventory")
    ids=tuple(verify_entry(group,log_public,publics,session,candidate,x) for x in entries)
    need(len(set(ids))==len(ids),"duplicate member")
    return tuple(sorted(ids))
