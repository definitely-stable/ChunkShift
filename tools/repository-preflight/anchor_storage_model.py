"""Pure local anchor write contract, NOT a filesystem or trust source.

Independent virgin allocation, fresh observations under one exclusive writer,
and live ledger ACK are modeled inputs, not guarantees established here.
"""
from dataclasses import dataclass
from enum import Enum, auto
from anchor_framing import Identity, Record, decode, encode
from intent_framing import Anchor, FRAME_BYTES, MAX_BYTES, ScanState, genesis, scan
from intent_model import Effect, InvalidIntent


class ReadKind(Enum):
    MISSING = auto()
    UNAVAILABLE = auto()
    BYTES = auto()


@dataclass(frozen=True)
class Read:
    kind: ReadKind
    data: bytes | None = None

    def __post_init__(self):
        if (type(self.kind) is not ReadKind or
                (self.kind is ReadKind.BYTES and type(self.data) is not bytes) or
                (self.kind is not ReadKind.BYTES and self.data is not None)):
            raise InvalidIntent("invalid observation")


class Relation(Enum):
    PRIOR_ABSENT = auto()
    OLD = auto()
    NEW = auto()
    MISSING = auto()
    UNAVAILABLE = auto()
    INVALID = auto()
    OTHER = auto()


@dataclass(frozen=True)
class Plan:
    identity: Identity
    prior: bytes | None
    proposed: bytes
    before: bytes
    after: bytes

    @property
    def bootstrap(self):
        return self.prior is None


def plan_bootstrap(identity, current, image, *, virgin_allocation, ledger_create_ack):
    """Candidate planning only; not a persisted bootstrap permit or allocator."""
    if (type(identity) is not Identity or type(current) is not Read or
            current.kind is not ReadKind.MISSING or type(image) is not bytes or image != b"" or
            virgin_allocation is not True or ledger_create_ack is not True):
        raise InvalidIntent("bootstrap not admitted")
    a = Anchor(identity.ledger, 0, genesis(identity.ledger))
    return Plan(identity, None, encode(Record(identity, a)), image, image)


def plan_advance(identity, current, before, after, *, ledger_append_ack):
    if (type(identity) is not Identity or type(current) is not Read or
            current.kind is not ReadKind.BYTES or type(before) is not bytes or
            type(after) is not bytes or len(after) > MAX_BYTES or
            len(after) != len(before) + FRAME_BYTES or not after.startswith(before) or
            ledger_append_ack is not True):
        raise InvalidIntent("append not admitted")
    old = decode(current.data, identity).anchor
    if scan(before, identity.ledger, trusted_anchor=old).state is not ScanState.ANCHORED:
        raise InvalidIntent("old image not exactly anchored")
    scanned = scan(after, identity.ledger)
    if scanned.state is not ScanState.UNANCHORED or len(scanned.records) != old.count + 1:
        raise InvalidIntent("new history invalid")
    new = Anchor(identity.ledger, old.count + 1, scanned.tip)
    return Plan(identity, current.data, encode(Record(identity, new)), before, after)


def relation(plan, observed):
    """Diagnostic relative to one attempt. NEW never means live ACK."""
    if type(plan) is not Plan or type(observed) is not Read:
        raise InvalidIntent("invalid comparison input")
    if observed.kind is ReadKind.UNAVAILABLE:
        return Relation.UNAVAILABLE
    if observed.kind is ReadKind.MISSING:
        return Relation.PRIOR_ABSENT if plan.bootstrap else Relation.MISSING
    try:
        decode(observed.data, plan.identity)
    except InvalidIntent:
        return Relation.INVALID
    if observed.data == plan.proposed:
        return Relation.NEW
    if observed.data == plan.prior:
        return Relation.OLD
    return Relation.OTHER


class Step(Enum):
    OPEN_PARENT = auto()
    CHECK_CURRENT = auto()
    CREATE_TEMP = auto()
    WRITE_TEMP = auto()
    FLUSH_TEMP = auto()
    CLOSE_TEMP = auto()
    VERIFY_TEMP = auto()
    RECHECK_CURRENT = auto()
    INSTALL_EXCLUSIVE = auto()
    REPLACE_CURRENT = auto()
    FLUSH_PARENT = auto()
    VERIFY_CURRENT = auto()
    VERIFY_LEDGER = auto()
    CLOSE_PARENT = auto()
    RETURN_ACK = auto()


def sequence(bootstrap):
    if type(bootstrap) is not bool:
        raise InvalidIntent("invalid mode")
    return (Step.OPEN_PARENT, Step.CHECK_CURRENT, Step.CREATE_TEMP,
            Step.WRITE_TEMP, Step.FLUSH_TEMP, Step.CLOSE_TEMP, Step.VERIFY_TEMP,
            Step.RECHECK_CURRENT, Step.INSTALL_EXCLUSIVE if bootstrap else Step.REPLACE_CURRENT,
            Step.FLUSH_PARENT, Step.VERIFY_CURRENT, Step.VERIFY_LEDGER,
            Step.CLOSE_PARENT, Step.RETURN_ACK)


class WriteAttempt:
    """One modeled invocation. Caller models exclusive lease and real ACKs.

    No lock acquisition, physical persistence or trusted receipt is implemented.
    Reconstructing a plan is not authorization for a new invocation.
    """
    def __init__(self, plan, *, exclusive_writer):
        if type(plan) is not Plan or exclusive_writer is not True:
            raise InvalidIntent("exclusive writer and validated plan required")
        if plan.bootstrap:
            canonical = plan_bootstrap(plan.identity, Read(ReadKind.MISSING), plan.before,
                                       virgin_allocation=True, ledger_create_ack=True)
        else:
            canonical = plan_advance(plan.identity, Read(ReadKind.BYTES, plan.prior),
                                     plan.before, plan.after, ledger_append_ack=True)
        if canonical != plan:
            raise InvalidIntent("noncanonical plan")
        self._plan = plan
        self._steps = sequence(plan.bootstrap)
        self._index = 0
        self._stopped = False

    @property
    def acknowledged(self):
        return not self._stopped and self._index == len(self._steps)

    @property
    def next_step(self):
        return None if self._stopped or self.acknowledged else self._steps[self._index]

    def abort(self):
        if not self.acknowledged:
            self._stopped = True

    def step(self, step, effect, *, evidence=None):
        expected = self.next_step
        if expected is None:
            raise InvalidIntent("attempt no longer live")
        self._stopped = True
        if type(step) is not Step or step is not expected or type(effect) is not Effect:
            raise InvalidIntent("invalid anchor step")
        if effect is not Effect.ACK:
            if evidence is not None:
                raise InvalidIntent("uncertain step cannot carry acknowledged evidence")
            return False
        plan = self._plan
        prior = Relation.PRIOR_ABSENT if plan.bootstrap else Relation.OLD
        if step in (Step.CHECK_CURRENT, Step.RECHECK_CURRENT):
            if relation(plan, evidence) is not prior:
                raise InvalidIntent("current anchor differs")
        elif step is Step.VERIFY_TEMP:
            if type(evidence) is not bytes or evidence != plan.proposed:
                raise InvalidIntent("temporary anchor differs")
        elif step is Step.VERIFY_CURRENT:
            if relation(plan, evidence) is not Relation.NEW:
                raise InvalidIntent("installed anchor differs")
        elif step is Step.VERIFY_LEDGER:
            if type(evidence) is not bytes or evidence != plan.after:
                raise InvalidIntent("ledger changed")
        elif evidence is not None:
            raise InvalidIntent("unexpected evidence")
        self._index += 1
        self._stopped = False
        return self.acknowledged
