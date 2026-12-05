"""R1-C.3c.6b bounded recovery proposal, never an executor capability.

Trust source, exclusive lease, monotonic namespace revision and observation
sample ordinals are independently supplied *model assumptions*. No physical
lease, authentication, durable epoch, clock or anti-rollback mechanism.
One sequential session; no thread safety or cross-process token semantics.
"""
from dataclasses import dataclass, replace
from enum import Enum, auto

from anchor_framing import Identity, decode
from anchor_storage_model import Read, ReadKind
from integrated_pack_observation import PackRead, canonical, observe
from intent_framing import Anchor, ScanState, scan
from intent_model import Binding, InvalidIntent, Kind, replay
from recovery_decision import decide


def require(condition, message):
    if not condition:
        raise InvalidIntent(message)


def counter(value):
    return type(value) is int and 0 <= value < (1 << 64)


def valid_binding(binding):
    return (type(binding) is Binding and
            all(canonical(v) for v in (binding.transaction, binding.pack, binding.digest)) and
            type(binding.length) is int and 0 < binding.length < (1 << 63))


class Scope(Enum):
    REVIEW_ABORT = auto()
    REVIEW_RECONCILE = auto()
    REVIEW_PREPARED = auto()


@dataclass(frozen=True)
class TrustedCheckpoint:
    """Provisioned out of band in the model, never decoded from a Sample.

    This value type is not proof of authenticity. Production needs a
    separately qualified provider that supplies the trusted *current* anchor.
    """
    identity: Identity
    binding: Binding
    suite: int
    anchor: Anchor

    def __post_init__(self):
        require(type(self.identity) is Identity and valid_binding(self.binding) and
                type(self.suite) is int and self.suite in (1, 2) and
                type(self.anchor) is Anchor and
                self.anchor.ledger_id == self.identity.ledger, "invalid checkpoint")


@dataclass(frozen=True)
class Sample:
    identity: Identity
    binding: Binding
    suite: int
    lease_id: str
    revision: int
    ordinal: int
    stable_exclusive: bool
    current: Read
    ledger: Read
    temporary: Read
    pack: PackRead

    def __post_init__(self):
        require(type(self.identity) is Identity and valid_binding(self.binding) and
                type(self.suite) is int and self.suite in (1, 2) and
                canonical(self.lease_id) and counter(self.revision) and
                counter(self.ordinal) and type(self.stable_exclusive) is bool and
                all(type(r) is Read for r in (self.current, self.ledger, self.temporary)) and
                type(self.pack) is PackRead, "invalid observation sample")


@dataclass(frozen=True, eq=False)
class Proposal:
    """Opaque by object identity within its issuing session, not a credential."""
    scope: Scope

    def __copy__(self):
        raise InvalidIntent("proposal cannot be copied")

    def __deepcopy__(self, memo):
        raise InvalidIntent("proposal cannot be copied")

    def __reduce_ex__(self, protocol):
        raise InvalidIntent("proposal cannot be serialized")

    @property
    def authority(self):
        return "NONE"


@dataclass(frozen=True)
class ReviewReceipt:
    scope: Scope

    @property
    def authority(self):
        return "NONE"

    @property
    def ack_status(self):
        return "UNKNOWN"


class Session:
    """Single-use, sequential, in-memory proposal validation experiment.

    Lease id, revision and ordinal floor come from the modeled lease source.
    The modeled observer must increment revision on every relevant change,
    including same-byte ABA, and advance ordinal on each fresh capture.
    Revoke on lease loss, even if a subsequent acquisition has equal bytes.
    A failed issue or consume burns this session. No retry, renewal or I/O.
    """
    def __init__(self, checkpoint, *, lease_id, revision, ordinal_floor):
        # A session cannot be reset by re-invoking its initializer.
        require(not hasattr(self, "_state"), "session cannot be reinitialized")
        require((checkpoint is None or type(checkpoint) is TrustedCheckpoint) and
                canonical(lease_id) and counter(revision) and counter(ordinal_floor),
                "invalid modeled lease source")
        self._checkpoint = checkpoint
        self._lease_id = lease_id
        self._revision = revision
        self._floor = ordinal_floor
        self._state = "new"
        self._proposal = None
        self._sample = None

    # Shallow copying a pending session would duplicate mutable lifecycle
    # state while retaining the same issued Proposal object. Reject ordinary
    # Python copying/serialization instead of relying on caller discipline.
    def __copy__(self):
        raise InvalidIntent("session cannot be copied")

    def __deepcopy__(self, memo):
        raise InvalidIntent("session cannot be copied")

    def __reduce_ex__(self, protocol):
        raise InvalidIntent("session cannot be serialized")

    @property
    def state(self):
        return self._state

    def revoke(self):
        self._state = "closed"
        self._proposal = None
        self._sample = None

    def _validate(self, sample, scope, floor):
        cp = self._checkpoint
        require(type(sample) is Sample and type(scope) is Scope, "invalid proposal input")
        require(cp is not None, "missing independent checkpoint")
        require(sample.identity == cp.identity and sample.binding == cp.binding and
                sample.suite == cp.suite, "checkpoint binding mismatch")
        require(sample.lease_id == self._lease_id and sample.stable_exclusive and
                sample.revision == self._revision and sample.ordinal > floor,
                "lease or freshness mismatch")
        observed = observe(sample.identity, sample.current, sample.ledger,
                           sample.temporary, sample.binding, sample.pack,
                           stable_exclusive=sample.stable_exclusive)
        decision = decide(observed)
        require(decision.disposition.name == scope.name and
                decision.authority == "NONE" and decision.ack_status == "UNKNOWN",
                "scope not admitted by observation")
        require(sample.current.kind is ReadKind.BYTES and sample.ledger.kind is ReadKind.BYTES and
                sample.temporary.kind is ReadKind.MISSING, "incomplete sample")
        # Never pass an anchor derived from observed current as trusted_anchor.
        require(decode(sample.current.data, cp.identity).anchor == cp.anchor,
                "observed current differs from trusted checkpoint")
        parsed = scan(sample.ledger.data, cp.identity.ledger, trusted_anchor=cp.anchor)
        require(parsed.state is ScanState.ANCHORED, "untrusted ledger extent")
        record = replay(parsed.records).get(cp.binding.transaction)
        expected_kind = Kind.PREPARED if scope is Scope.REVIEW_PREPARED else Kind.INTENT
        require(record is not None and record.binding == cp.binding and
                record.kind is expected_kind, "trusted transaction mismatch")
        if scope is Scope.REVIEW_ABORT:
            require(sample.pack.read.kind is ReadKind.MISSING, "abort review requires absent Pack")
        else:
            require(sample.pack.descriptor is not None and sample.pack.descriptor.suite == cp.suite,
                    "Pack suite mismatch")
        return decision

    def issue(self, sample, scope):
        prior = self._state
        self.revoke()
        require(prior == "new", "session already used")
        self._validate(sample, scope, self._floor)
        proposal = Proposal(scope)
        self._sample, self._proposal = sample, proposal
        self._state = "pending"
        return proposal

    def consume(self, proposal, fresh, scope):
        prior, issued, captured = self._state, self._proposal, self._sample
        self.revoke()
        require(prior == "pending" and proposal is issued and
                type(proposal) is Proposal and scope is issued.scope,
                "foreign, reused or wrong-scope proposal")
        self._validate(fresh, scope, captured.ordinal)
        # Exact immutable input equality, apart from the new capture ordinal.
        # Revision is checked independently, so same-byte ABA is not accepted
        # under the modeled revision-source contract.
        require(replace(fresh, ordinal=captured.ordinal) == captured,
                "observation changed since proposal")
        return ReviewReceipt(scope)
