"""Read-only local observation classifier; never an authority or recovery permit.

The caller models a stable namespace and an exclusive fresh observation.
No filesystem reads, lock acquisition, ACK reconstruction, or mutation.
"""
from enum import Enum, auto

from anchor_framing import Identity, decode
from anchor_storage_model import Read, ReadKind
from intent_framing import FRAME_BYTES, MAX_BYTES, ScanState, genesis, scan
from intent_model import InvalidIntent


class Observation(Enum):
    UNSTABLE = auto()
    UNAVAILABLE = auto()
    MISSING_ANCHOR = auto()
    MISSING_LEDGER = auto()
    RESIDUAL_TEMP = auto()
    INVALID_ANCHOR = auto()
    INVALID_LEDGER = auto()
    INCOMPLETE_LEDGER = auto()
    LIMIT_EXCEEDED = auto()
    LEDGER_BEHIND = auto()
    TIP_CONFLICT = auto()
    UNANCHORED_EXTENSION = auto()
    EXACT_OBSERVED_ONLY = auto()


def classify(identity, current, ledger, temporary, *, stable_exclusive):
    """Classify bytes, not freshness or durability; all outputs lack authority.

    Missing is not virgin allocation. A residual temporary name is never
    adopted or deleted. Even exact bytes may follow lost ACK or joint rollback.
    The stable_exclusive flag is a model assumption, not a physical witness.
    """
    if (type(identity) is not Identity or
            any(type(x) is not Read for x in (current, ledger, temporary)) or
            type(stable_exclusive) is not bool):
        raise InvalidIntent("invalid reconciliation input")
    if not stable_exclusive:
        return Observation.UNSTABLE
    if any(x.kind is ReadKind.UNAVAILABLE for x in (current, ledger, temporary)):
        return Observation.UNAVAILABLE
    if current.kind is ReadKind.MISSING:
        return Observation.MISSING_ANCHOR
    if ledger.kind is ReadKind.MISSING:
        return Observation.MISSING_LEDGER
    if temporary.kind is not ReadKind.MISSING:
        return Observation.RESIDUAL_TEMP
    try:
        anchor = decode(current.data, identity).anchor
    except InvalidIntent:
        return Observation.INVALID_ANCHOR
    data = ledger.data
    if len(data) > MAX_BYTES:
        return Observation.LIMIT_EXCEEDED
    # Deliberately never pass observed current as trusted_anchor.
    parsed = scan(data, identity.ledger)
    if parsed.state is ScanState.INCOMPLETE_TAIL:
        return Observation.INCOMPLETE_LEDGER
    if parsed.state is not ScanState.UNANCHORED:
        return Observation.INVALID_LEDGER
    if len(parsed.records) < anchor.count:
        return Observation.LEDGER_BEHIND
    prefix_tip = (genesis(identity.ledger) if anchor.count == 0 else
                  data[anchor.count * FRAME_BYTES - 32:anchor.count * FRAME_BYTES])
    if prefix_tip != anchor.tip:
        return Observation.TIP_CONFLICT
    if len(parsed.records) > anchor.count:
        return Observation.UNANCHORED_EXTENSION
    return Observation.EXACT_OBSERVED_ONLY
