"""Independent bottom-up frontier tree and iterative interval path oracle.

No imports from the candidate generator or verifier. Nodes retain intervals;
the right fringe is folded after equal-size peak merges.
"""
from dataclasses import dataclass
from hashlib import sha256


@dataclass(frozen=True)
class Node:
    start: int
    end: int
    digest: bytes
    left: object = None
    right: object = None


def join(a,b):
    if a.end != b.start:
        raise AssertionError("noncontiguous oracle nodes")
    return Node(a.start,b.end,sha256(b"\x01"+a.digest+b.digest).digest(),a,b)


def tree(scope,payloads):
    frontier = []
    for i,payload in enumerate(payloads):
        data = b"ChunkShift.TransparencyLeafLab.v1\0"+bytes.fromhex(scope)+payload
        node = Node(i,i+1,sha256(b"\x00"+data).digest())
        while frontier and frontier[-1].end-frontier[-1].start == node.end-node.start:
            node = join(frontier.pop(),node)
        frontier.append(node)
    if not frontier:
        raise ValueError("no bootstrap in this experiment")
    node = frontier.pop()
    while frontier:
        node = join(frontier.pop(),node)
    return node


def proof(head,old_size):
    """Walk interval boundaries; emit siblings from deepest to root."""
    if not 1 <= old_size <= head.end or head.start != 0:
        raise ValueError("invalid oracle size")
    node = head
    siblings = []
    include = False
    while old_size != node.end:
        if old_size <= node.left.end:
            siblings.append(node.right.digest)
            node = node.left
        else:
            siblings.append(node.left.digest)
            node = node.right
            include = True
    return ((node.digest,) if include else ()) + tuple(reversed(siblings))
