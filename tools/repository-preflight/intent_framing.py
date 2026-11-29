"""R1-C.3b bounded byte-level experiment, NOT a persisted Repository format.

The caller supplies a positively trusted *current* anchor independently of
the bytes. This model does not establish anchor durability or authenticity.
No scan result authorizes a repair, append, adoption, publication or deletion.
"""
from dataclasses import dataclass
from enum import Enum, auto
import hashlib
import re
import struct

from intent_model import Binding, InvalidIntent, Kind, Record, Verdict, recover, replay

MAGIC = b"CSILAB01"
DOMAIN = b"ChunkShift.IntentLab.Frame.v1\0"
GENESIS_DOMAIN = b"ChunkShift.IntentLab.Genesis.v1\0"
BODY = struct.Struct(">8sB7sQ32s32s32s32sQ")
FRAME_BYTES = BODY.size + 32
MAX_RECORDS = 4096
MAX_BYTES = MAX_RECORDS * FRAME_BYTES
MAX_LENGTH = (1 << 63) - 1
ZERO_RESERVED = bytes(7)
KIND_CODE = {Kind.INTENT: 1, Kind.PREPARED: 2}
CODE_KIND = {value: key for key, value in KIND_CODE.items()}


class ScanState(Enum):
    ANCHORED = auto()
    UNANCHORED = auto()
    INCOMPLETE_TAIL = auto()
    CORRUPT = auto()
    INVALID_HISTORY = auto()
    ANCHOR_MISMATCH = auto()
    LIMIT_EXCEEDED = auto()


def _id(value):
    if type(value) is not bytes or len(value) != 32 or value == bytes(32):
        raise InvalidIntent("invalid experimental ledger identity")
    return value


def _hex(value):
    if type(value) is not str or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise InvalidIntent("expected canonical 256-bit hex")
    return bytes.fromhex(value)


def genesis(ledger_id):
    return hashlib.sha256(GENESIS_DOMAIN + _id(ledger_id)).digest()


@dataclass(frozen=True)
class Anchor:
    ledger_id: bytes
    count: int
    tip: bytes

    def __post_init__(self):
        _id(self.ledger_id)
        if (type(self.count) is not int or not 0 <= self.count <= MAX_RECORDS or
                type(self.tip) is not bytes or len(self.tip) != 32 or
                (self.count == 0 and self.tip != genesis(self.ledger_id))):
            raise InvalidIntent("invalid anchor")


@dataclass(frozen=True)
class Scan:
    state: ScanState
    records: tuple[Record, ...]
    verified_bytes: int
    tip: bytes | None


def frame_digest(ledger_id, body):
    return hashlib.sha256(DOMAIN + _id(ledger_id) + body).digest()


def encode_frame(ledger_id, sequence, previous, record):
    # Structural encoder only; semantic validation belongs to encode_history
    # and scan. Allows constructing checksum-valid invalid histories in tests.
    _id(ledger_id)
    if (type(sequence) is not int or not 1 <= sequence <= MAX_RECORDS or
            type(previous) is not bytes or len(previous) != 32 or
            type(record) is not Record or type(record.kind) is not Kind or
            type(record.binding) is not Binding):
        raise InvalidIntent("invalid frame input")
    b = record.binding
    if not 1 <= b.length <= MAX_LENGTH:
        raise InvalidIntent("invalid physical length")
    body = BODY.pack(MAGIC, KIND_CODE[record.kind], ZERO_RESERVED, sequence, previous,
                     _hex(b.transaction), _hex(b.pack), _hex(b.digest), b.length)
    return body + frame_digest(ledger_id, body)


def encode_history(ledger_id, records):
    _id(ledger_id)
    if type(records) is not tuple or len(records) > MAX_RECORDS:
        raise InvalidIntent("bounded immutable history required")
    replay(records)
    tip = genesis(ledger_id)
    frames = []
    for seq, record in enumerate(records, 1):
        frame = encode_frame(ledger_id, seq, tip, record)
        frames.append(frame)
        tip = frame[-32:]
    return b"".join(frames), Anchor(ledger_id, len(records), tip)


def scan(data, ledger_id, *, trusted_anchor=None):
    """Parse from byte zero, never resynchronize past a bad frame.

    Only ANCHORED is a trusted prefix for diagnostic recovery. The supplied
    anchor is a model input, not something to synthesize from observed data.
    Even an exact valid extension beyond it is ambiguous.
    """
    tip = genesis(ledger_id)
    if type(data) is not bytes:
        raise InvalidIntent("immutable byte input required")
    if len(data) > MAX_BYTES:
        return Scan(ScanState.LIMIT_EXCEEDED, (), 0, None)
    records = []
    offset = 0
    while len(data) - offset >= FRAME_BYTES:
        frame = data[offset:offset + FRAME_BYTES]
        body, digest = frame[:-32], frame[-32:]
        magic, code, reserved, seq, prev, tx, pack, expected, length = BODY.unpack(body)
        if (digest != frame_digest(ledger_id, body) or magic != MAGIC or
                code not in CODE_KIND or reserved != ZERO_RESERVED or
                seq != len(records) + 1 or prev != tip or not 1 <= length <= MAX_LENGTH):
            return Scan(ScanState.CORRUPT, tuple(records), offset, tip)
        records.append(Record(CODE_KIND[code], Binding(tx.hex(), pack.hex(), expected.hex(), length)))
        tip = digest
        offset += FRAME_BYTES

    # Validate semantic transitions once, including uniqueness across all
    # structurally valid frames; do not infer trust from an intact checksum.
    prefix = tuple(records)
    try:
        replay(prefix)
    except InvalidIntent:
        return Scan(ScanState.INVALID_HISTORY, prefix, offset, tip)
    if offset != len(data):
        return Scan(ScanState.INCOMPLETE_TAIL, prefix, offset, tip)
    if trusted_anchor is None:
        return Scan(ScanState.UNANCHORED, prefix, offset, tip)
    if type(trusted_anchor) is not Anchor or trusted_anchor != Anchor(ledger_id, len(prefix), tip):
        return Scan(ScanState.ANCHOR_MISMATCH, prefix, offset, tip)
    return Scan(ScanState.ANCHORED, prefix, offset, tip)


def recover_bytes(data, ledger_id, binding, observation, *, trusted_anchor=None, owned):
    result = scan(data, ledger_id, trusted_anchor=trusted_anchor)
    if result.state is not ScanState.ANCHORED:
        return Verdict.QUARANTINE
    return recover(result.records, binding, observation, trusted_prefix=True, owned=owned)
