"""Bounded symbolic resource-side fencing contract, not product authority."""
from dataclasses import dataclass, replace

SCOPE = "repo/ref/main"
WRITERS = ("A", "B")
GENS = ("g0", "gA", "gB")
OPS = ("opA", "opB")


@dataclass(frozen=True)
class Grant:
    scope: str
    owner: str
    epoch: int


@dataclass(frozen=True)
class Request:
    scope: str
    owner: str
    epoch: int
    op: str
    expected_ref: str
    expected_revision: int
    candidate: str


@dataclass(frozen=True)
class Record:
    request: Request
    revision: int


@dataclass(frozen=True)
class State:
    epoch: int = 0
    owner: str = ""
    ref: str = "g0"
    revision: int = 0
    prepared: tuple = ()
    records: tuple = ()
    grants: tuple = ()


def activate(s, owner):
    # Trusted controller and authenticated owner are model assumptions.
    if type(owner) is not str or owner not in WRITERS or s.epoch >= 2:
        return s, "DENIED"
    grant = Grant(SCOPE, owner, s.epoch + 1)
    return replace(s, epoch=grant.epoch, owner=owner, grants=s.grants+(grant,)), "ACTIVATED"


def prepare(s, candidate):
    # Complete durable immutable view is assumed, not physically verified.
    if (type(candidate) is not str or candidate not in GENS[1:]
            or any(p[0]==candidate for p in s.prepared)):
        return s, "DENIED"
    return replace(s, prepared=tuple(sorted(s.prepared+((candidate,s.ref,s.revision),)))), "PREPARED"


def valid_request(r):
    return (type(r) is Request
            and all(type(x) is str for x in
                    (r.scope,r.owner,r.op,r.expected_ref,r.candidate))
            and r.scope==SCOPE and r.owner in WRITERS
            and type(r.epoch) is int and 1<=r.epoch<=2 and r.op in OPS
            and type(r.expected_revision) is int and 0<=r.expected_revision<=2
            and r.expected_ref in GENS and r.candidate in GENS[1:])


def publish(s, r, lose_response=False):
    if not valid_request(r) or type(lose_response) is not bool:
        return s, "DENIED"
    if any(x.request.op==r.op for x in s.records):
        return s, "RECONCILE_REQUIRED"
    if (r.epoch,r.owner)!=(s.epoch,s.owner):
        return s, "STALE"
    if (r.expected_ref,r.expected_revision)!=(s.ref,s.revision):
        return s, "CONFLICT"
    if ((r.candidate,r.expected_ref,r.expected_revision) not in s.prepared
            or r.candidate==s.ref
            or any(x.request.candidate==r.candidate for x in s.records)):
        return s, "INCOMPLETE_OR_REUSED"
    # One modeled atomic transition, no actual durable backend.
    revision=s.revision+1
    target=replace(s,ref=r.candidate,revision=revision,
                   records=s.records+(Record(r,revision),))
    return target, "UNKNOWN" if lose_response else "MODEL_COMMITTED"


def not_dispatched(s,r):
    return (s,"UNKNOWN") if valid_request(r) else (s,"DENIED")


def reconcile(s,r):
    if not valid_request(r):
        return "DENIED"
    for record in s.records:
        if record.request.op==r.op:
            return "HISTORICAL_COMMIT" if record.request==r else "BINDING_CONFLICT"
    return "UNKNOWN"
