"""Bounded, single-candidate Pack/Ledger/Anchor observation model.

No trusted-prefix recovery, live ACK, durability, adoption or publication.
Verifier evidence and exclusive/owned namespace facts are modeled inputs.
The raw bytes are bounded lab inputs, not a production buffering strategy.
"""
from dataclasses import dataclass
from enum import Enum, auto
import hashlib
import re
import struct

from anchor_storage_model import Read, ReadKind
from intent_framing import ScanState, scan
from intent_model import Binding, InvalidIntent, Kind, replay
from reconciliation_observation import Observation, classify as classify_pair

MAX_PACK_BYTES = 4 * 1024 * 1024
MAX_FRAMES = 1024


def canonical(value):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None


@dataclass(frozen=True)
class Descriptor:
    """Modeled full RawPackReader receipt, not a verifier implementation."""
    pack_id: str
    digest: str
    length: int
    suite: int
    frames: int

    def __post_init__(self):
        if (not canonical(self.pack_id) or not canonical(self.digest) or
                type(self.length) is not int or not 236 <= self.length <= MAX_PACK_BYTES or
                type(self.suite) is not int or self.suite not in (1, 2) or
                type(self.frames) is not int or not 1 <= self.frames <= MAX_FRAMES):
            raise InvalidIntent("invalid modeled pack descriptor")


class Verification(Enum):
    NOT_ATTEMPTED = auto()
    REJECTED = auto()
    VERIFIED = auto()


@dataclass(frozen=True)
class PackRead:
    read: Read
    verification: Verification
    descriptor: Descriptor | None
    owned: bool

    def __post_init__(self):
        if (type(self.read) is not Read or type(self.verification) is not Verification or
                type(self.owned) is not bool or
                (self.verification is Verification.VERIFIED and type(self.descriptor) is not Descriptor) or
                (self.verification is not Verification.VERIFIED and self.descriptor is not None) or
                (self.read.kind is not ReadKind.BYTES and
                 (self.verification is not Verification.NOT_ATTEMPTED or self.owned))):
            raise InvalidIntent("invalid pack observation")


class Verdict(Enum):
    PAIR_NOT_EXACT = auto()
    BINDING_CONFLICT = auto()
    PACK_UNAVAILABLE = auto()
    PACK_LIMIT_EXCEEDED = auto()
    PACK_INVALID = auto()
    PACK_UNVERIFIED = auto()
    PACK_UNOWNED = auto()
    PACK_MISMATCH = auto()
    UNREGISTERED_PACK = auto()
    NO_INTENT_OBSERVED = auto()
    INTENT_PACK_ABSENT = auto()
    INTENT_PACK_EXACT = auto()
    PREPARED_PACK_MISSING = auto()
    PREPARED_PACK_EXACT_REVIEW = auto()


@dataclass(frozen=True)
class Result:
    pair: Observation
    verdict: Verdict

    @property
    def authority(self):
        return "NONE"


def matches_bytes(data, descriptor):
    # Re-bind the modeled full-verifier receipt to these exact bytes. This
    # limited P0 header check and physical SHA-256 are NOT full verification:
    # CRC, logical hashes, index geometry and EOF remain verifier obligations.
    return (len(data) == descriptor.length and len(data) >= 236 and
            data[:8] == b"CSRAWPK0" and
            struct.unpack_from("<HHHH", data, 8) == (1, 64, descriptor.suite, 0) and
            data[16:48].hex() == descriptor.pack_id and data[48:64] == bytes(16) and
            hashlib.sha256(data).hexdigest() == descriptor.digest)


def observe(identity, current, ledger, temporary, expected, pack, *, stable_exclusive):
    """Diagnose only one independently supplied candidate binding.

    Even an exact matching prepared observation may follow lost ACK or joint
    rollback. Never promote observed anchor to trusted_anchor; no recover().
    """
    if (type(expected) is not Binding or type(pack) is not PackRead or
            not all(canonical(v) for v in (expected.transaction, expected.pack, expected.digest))):
        raise InvalidIntent("invalid integrated observation input")
    pair = classify_pair(identity, current, ledger, temporary,
                         stable_exclusive=stable_exclusive)
    def result(v):
        return Result(pair, v)
    if pair is not Observation.EXACT_OBSERVED_ONLY:
        return result(Verdict.PAIR_NOT_EXACT)
    parsed = scan(ledger.data, identity.ledger)
    if parsed.state is not ScanState.UNANCHORED:
        raise InvalidIntent("inconsistent observation model")
    states = replay(parsed.records)
    record = states.get(expected.transaction)
    if ((record is not None and record.binding != expected) or
            (record is None and any(r.binding.pack == expected.pack for r in states.values()))):
        return result(Verdict.BINDING_CONFLICT)
    if pack.read.kind is ReadKind.UNAVAILABLE:
        return result(Verdict.PACK_UNAVAILABLE)
    if pack.read.kind is ReadKind.MISSING:
        if record is None:
            return result(Verdict.NO_INTENT_OBSERVED)
        return result(Verdict.INTENT_PACK_ABSENT if record.kind is Kind.INTENT
                      else Verdict.PREPARED_PACK_MISSING)
    data = pack.read.data
    if len(data) > MAX_PACK_BYTES or expected.length > MAX_PACK_BYTES:
        return result(Verdict.PACK_LIMIT_EXCEEDED)
    if pack.verification is Verification.REJECTED:
        return result(Verdict.PACK_INVALID)
    if pack.verification is not Verification.VERIFIED:
        return result(Verdict.PACK_UNVERIFIED)
    descriptor = pack.descriptor
    if not matches_bytes(data, descriptor):
        return result(Verdict.PACK_MISMATCH)
    if (descriptor.pack_id, descriptor.digest, descriptor.length) != (
            expected.pack, expected.digest, expected.length):
        return result(Verdict.PACK_MISMATCH)
    if not pack.owned:
        return result(Verdict.PACK_UNOWNED)
    if record is None:
        return result(Verdict.UNREGISTERED_PACK)
    return result(Verdict.INTENT_PACK_EXACT if record.kind is Kind.INTENT
                  else Verdict.PREPARED_PACK_EXACT_REVIEW)
