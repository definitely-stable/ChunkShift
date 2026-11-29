"""R1-C.3a abstract private-intent protocol; NOT a persistent ledger/backend.

Atomic record survival, a trusted complete replay prefix and exact observations
are modeled inputs, not physical durability or namespace ownership guarantees.
No recovery verdict grants publication, adoption, deletion or retry authority.
"""
from dataclasses import dataclass
from enum import Enum, auto


class InvalidIntent(ValueError):
    pass


class Kind(Enum):
    INTENT = auto()
    PREPARED = auto()


class Observation(Enum):
    ABSENT = auto()
    EXACT = auto()
    MISMATCH = auto()
    UNREADABLE = auto()


class Verdict(Enum):
    NO_INTENT = auto()
    INTENT_ONLY = auto()
    PREPARED_REVIEW = auto()
    QUARANTINE = auto()


class Effect(Enum):
    ACK = auto()
    LOST_BEFORE = auto()
    LOST_AFTER = auto()


@dataclass(frozen=True)
class Binding:
    transaction: str
    pack: str
    digest: str
    length: int

    def __post_init__(self):
        if (any(type(v) is not str or not v for v in
                (self.transaction, self.pack, self.digest)) or
                type(self.length) is not int or self.length <= 0):
            raise InvalidIntent("invalid symbolic binding")


@dataclass(frozen=True)
class Record:
    kind: Kind
    binding: Binding


def replay(records):
    """Validate an entire trusted prefix; duplicate records are not retries."""
    states, packs = {}, set()
    for record in records:
        if (type(record) is not Record or type(record.binding) is not Binding or
                type(record.kind) is not Kind):
            raise InvalidIntent("invalid record")
        b = record.binding
        previous = states.get(b.transaction)
        if record.kind is Kind.INTENT:
            if previous is not None or b.pack in packs:
                raise InvalidIntent("transaction or physical identity reused")
            packs.add(b.pack)
        elif previous != Record(Kind.INTENT, b):
            raise InvalidIntent("prepared without matching unique intent")
        states[b.transaction] = record
    return states


def recover(records, binding, observation, *, trusted_prefix, owned):
    """Pure diagnostic verdict. Never return permission to modify a path."""
    if trusted_prefix is not True or type(observation) is not Observation or type(binding) is not Binding:
        return Verdict.QUARANTINE
    try:
        states = replay(records)
    except InvalidIntent:
        return Verdict.QUARANTINE
    record = states.get(binding.transaction)
    if record is None:
        # A physical identity reserved by a different transaction is not free.
        if any(r.binding.pack == binding.pack for r in states.values()):
            return Verdict.QUARANTINE
        return Verdict.NO_INTENT if observation is Observation.ABSENT else Verdict.QUARANTINE
    if record.binding != binding:
        return Verdict.QUARANTINE
    if observation in (Observation.MISMATCH, Observation.UNREADABLE):
        return Verdict.QUARANTINE
    if observation is Observation.EXACT and owned is not True:
        return Verdict.QUARANTINE
    if record.kind is Kind.INTENT:
        return Verdict.INTENT_ONLY
    return Verdict.PREPARED_REVIEW if observation is Observation.EXACT else Verdict.QUARANTINE


class LedgerModel:
    """One append is atomic in this model; a lost acknowledgement stops a writer."""
    def __init__(self):
        self._records = []

    @property
    def records(self):
        return tuple(self._records)

    def append(self, record, effect):
        if type(effect) is not Effect:
            raise InvalidIntent("unknown append outcome")
        replay((*self._records, record))
        if effect is not Effect.LOST_BEFORE:
            self._records.append(record)
        return effect is Effect.ACK


class Attempt:
    """Single-use modeled attempt; never resumes from a recovered prefix."""
    def __init__(self, ledger, binding):
        self.ledger, self.binding = ledger, binding
        self.phase = "new"

    def _require(self, phase):
        if self.phase != phase:
            raise InvalidIntent("wrong or stopped attempt phase")

    def intent(self, effect):
        self._require("new")
        self.phase = "stopped"
        if self.ledger.append(Record(Kind.INTENT, self.binding), effect):
            self.phase = "intent-ack"

    def create(self):
        self._require("intent-ack")
        self.phase = "created"

    def prepare(self, *, complete, effect):
        self._require("created")
        self.phase = "stopped"
        # Symbolic complete means every persistence step acknowledged,
        # not merely that the observed Pack bytes match.
        if complete is True and self.ledger.append(Record(Kind.PREPARED, self.binding), effect):
            self.phase = "prepared-ack"

    def crash(self):
        self.phase = "stopped"
