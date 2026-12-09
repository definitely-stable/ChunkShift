"""Bounded lab SHA-256 Merkle generation; not a Repository wire format."""
from hashlib import sha256
import re

MAX_LEAVES = 128
HASH_BYTES = 32
LEAF_DOMAIN = b"ChunkShift.TransparencyLeafLab.v1\0"


def valid_scope(scope):
    return type(scope) is str and re.fullmatch(r"[0-9a-f]{64}", scope) is not None and scope != "00"*32


def leaf_hash(scope, payload):
    if not valid_scope(scope) or type(payload) is not bytes or len(payload) != HASH_BYTES:
        raise ValueError("invalid leaf context or extent")
    return sha256(b"\x00" + LEAF_DOMAIN + bytes.fromhex(scope) + payload).digest()


def node_hash(left, right):
    return sha256(b"\x01" + left + right).digest()


def split(n):
    return 1 << ((n-1).bit_length()-1)


def _tree(hashes):
    if len(hashes) == 1:
        return hashes[0]
    k = split(len(hashes))
    return node_hash(_tree(hashes[:k]), _tree(hashes[k:]))


def _leaves(scope, payloads):
    if type(payloads) is not tuple or not 1 <= len(payloads) <= MAX_LEAVES:
        raise ValueError("invalid bounded history")
    return tuple(leaf_hash(scope, p) for p in payloads)


def root(scope, payloads):
    return _tree(_leaves(scope, payloads))


def _subproof(m, hashes, complete):
    n = len(hashes)
    if m == n:
        return () if complete else (_tree(hashes),)
    k = split(n)
    if m <= k:
        return _subproof(m, hashes[:k], complete) + (_tree(hashes[k:]),)
    return _subproof(m-k, hashes[k:], False) + (_tree(hashes[:k]),)


def consistency(scope, payloads, old_size):
    hashes = _leaves(scope, payloads)
    if type(old_size) is not int or not 1 <= old_size <= len(hashes):
        raise ValueError("invalid old size")
    return _subproof(old_size, hashes, True)
