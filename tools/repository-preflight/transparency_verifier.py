"""Independent bounded verifier of prefix consistency relative to a retained checkpoint.

No bootstrap, mutation, authentication, freshness or production authority.
"""
from dataclasses import dataclass
from hashlib import sha256
import json
import re

MAX_SIZE = 128
MAX_NODES = 8
MAX_WIRE = 2048


class InvalidProof(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise InvalidProof(message)


def digest(value):
    return type(value) is bytes and len(value) == 32


def hex_digest(value):
    require(type(value) is str and re.fullmatch(r"[0-9a-f]{64}",value) is not None,
            "noncanonical digest")
    return bytes.fromhex(value)


@dataclass(frozen=True)
class Checkpoint:
    scope: str
    size: int
    root: bytes

    def __post_init__(self):
        require(hex_digest(self.scope) != bytes(32), "zero scope")
        require(type(self.size) is int and 1 <= self.size <= MAX_SIZE, "invalid size")
        require(digest(self.root), "invalid root")


def _hash(left,right):
    return sha256(b"\x01"+left+right).digest()


def verify(old,new,proof):
    require(type(old) is Checkpoint and type(new) is Checkpoint, "invalid checkpoint")
    require(old.scope == new.scope, "foreign scope")
    require(old.size <= new.size, "rollback")
    require(type(proof) is tuple and len(proof) <= MAX_NODES and all(digest(x) for x in proof),
            "invalid proof extent")
    if old.size == new.size:
        require(not proof and old.root == new.root, "same-size fork or extra proof")
        return
    require(bool(proof), "empty extension proof")
    # RFC 9162 section 2.1.4.2, iterative verifier; no generator import.
    path = (old.root,)+proof if old.size & (old.size-1) == 0 else proof
    fn,sn = old.size-1,new.size-1
    while fn & 1:
        fn >>= 1
        sn >>= 1
    fr = sr = path[0]
    for node in path[1:]:
        require(sn != 0, "unused proof node")
        if fn & 1 or fn == sn:
            fr,sr = _hash(node,fr),_hash(node,sr)
            while fn and not fn & 1:
                fn >>= 1
                sn >>= 1
        else:
            sr = _hash(sr,node)
        fn >>= 1
        sn >>= 1
    require(sn == 0 and fr == old.root and sr == new.root, "inconsistent prefix")


def wire(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=True,
                      allow_nan=False).encode("ascii")


def as_wire(cp):
    return dict(scope=cp.scope,size=cp.size,root=cp.root.hex())


def _shape(value, fields):
    require(type(value) is dict and set(value) == set(fields), "invalid shape")


def _checkpoint(value):
    _shape(value,("scope","size","root"))
    return Checkpoint(value["scope"],value["size"],hex_digest(value["root"]))


def request(old,new,proof):
    return wire(dict(old=as_wire(old),new=as_wire(new),proof=[p.hex() for p in proof]))


def verify_request(trusted,raw):
    require(type(trusted) is Checkpoint, "missing trusted checkpoint")
    require(type(raw) is bytes and 0 < len(raw) <= MAX_WIRE, "invalid request extent")
    try:
        value = json.loads(raw.decode("ascii"))
        canonical = wire(value)
    except (ValueError,TypeError,RecursionError) as exc:
        raise InvalidProof("invalid canonical request") from exc
    require(canonical == raw, "noncanonical request")
    _shape(value,("old","new","proof"))
    old,new = _checkpoint(value["old"]),_checkpoint(value["new"])
    require(old == trusted, "trusted checkpoint mismatch")
    nodes = value["proof"]
    require(type(nodes) is list and len(nodes) <= MAX_NODES, "invalid proof extent")
    verify(old,new,tuple(hex_digest(node) for node in nodes))
