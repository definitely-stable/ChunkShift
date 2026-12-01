"""Experimental anchor bytes. Integrity is not authenticity or freshness."""
from dataclasses import dataclass
import hashlib
import struct
from intent_model import InvalidIntent
from intent_framing import Anchor

MAGIC = b"CSALAB01"
VERSION = 1
DOMAIN = b"ChunkShift.AnchorLab.Record.v1\0"
BODY = struct.Struct(">8sHH4s32s32sQ32s8s")
RECORD_BYTES = BODY.size + 32


def _identity(value):
    if type(value) is not bytes or len(value) != 32 or value == bytes(32):
        raise InvalidIntent("invalid 256-bit identity")


@dataclass(frozen=True)
class Identity:
    repository: bytes
    ledger: bytes

    def __post_init__(self):
        _identity(self.repository)
        _identity(self.ledger)


@dataclass(frozen=True)
class Record:
    identity: Identity
    anchor: Anchor

    def __post_init__(self):
        if (type(self.identity) is not Identity or type(self.anchor) is not Anchor or
                self.anchor.ledger_id != self.identity.ledger):
            raise InvalidIntent("anchor identity mismatch")


def encode(record):
    if type(record) is not Record:
        raise InvalidIntent("expected anchor record")
    a, identity = record.anchor, record.identity
    body = BODY.pack(MAGIC, VERSION, 0, bytes(4), identity.repository,
                     identity.ledger, a.count, a.tip, bytes(8))
    return body + hashlib.sha256(DOMAIN + body).digest()


def decode(data, expected):
    """Expected identity must be supplied independently, never from this file."""
    if type(expected) is not Identity or type(data) is not bytes or len(data) != RECORD_BYTES:
        raise InvalidIntent("invalid anchor input or extent")
    body, digest = data[:-32], data[-32:]
    if hashlib.sha256(DOMAIN + body).digest() != digest:
        raise InvalidIntent("anchor checksum mismatch")
    magic, version, flags, reserved, repository, ledger, count, tip, tail = BODY.unpack(body)
    if (magic != MAGIC or version != VERSION or flags != 0 or reserved != bytes(4) or
            tail != bytes(8) or repository != expected.repository or ledger != expected.ledger):
        raise InvalidIntent("unsupported or foreign anchor")
    return Record(expected, Anchor(ledger, count, tip))
