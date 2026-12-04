"""R1-C.3c.6a: pure advisory recovery decision contract.

An observation is not a trusted prefix, a lease capability, an ACK or a
publication permit. REVIEW labels name future contract obligations, never
actions. This lab module cannot issue an executor token.
"""
from dataclasses import dataclass
from enum import Enum, auto

from integrated_pack_observation import Result, Verdict
from reconciliation_observation import Observation
from intent_model import InvalidIntent


class Disposition(Enum):
    HOLD_UNCERTAIN = auto()
    HOLD_PAIR = auto()
    HOLD_CONFLICT = auto()
    HOLD_LIMIT = auto()
    HOLD_INVALID = auto()
    HOLD_UNVERIFIED = auto()
    HOLD_UNOWNED = auto()
    HOLD_UNREGISTERED = auto()
    NO_INTENT_OBSERVED = auto()
    REVIEW_ABORT = auto()
    REVIEW_RECONCILE = auto()
    HOLD_PREPARED_MISSING = auto()
    REVIEW_PREPARED = auto()


@dataclass(frozen=True)
class Decision:
    pair: Observation
    verdict: Verdict
    disposition: Disposition

    @property
    def authority(self):
        return "NONE"

    @property
    def ack_status(self):
        return "UNKNOWN"


_EXACT = {
    Verdict.BINDING_CONFLICT: Disposition.HOLD_CONFLICT,
    Verdict.PACK_UNAVAILABLE: Disposition.HOLD_UNCERTAIN,
    Verdict.PACK_LIMIT_EXCEEDED: Disposition.HOLD_LIMIT,
    Verdict.PACK_INVALID: Disposition.HOLD_INVALID,
    Verdict.PACK_UNVERIFIED: Disposition.HOLD_UNVERIFIED,
    Verdict.PACK_UNOWNED: Disposition.HOLD_UNOWNED,
    Verdict.PACK_MISMATCH: Disposition.HOLD_CONFLICT,
    Verdict.UNREGISTERED_PACK: Disposition.HOLD_UNREGISTERED,
    Verdict.NO_INTENT_OBSERVED: Disposition.NO_INTENT_OBSERVED,
    Verdict.INTENT_PACK_ABSENT: Disposition.REVIEW_ABORT,
    Verdict.INTENT_PACK_EXACT: Disposition.REVIEW_RECONCILE,
    Verdict.PREPARED_PACK_MISSING: Disposition.HOLD_PREPARED_MISSING,
    Verdict.PREPARED_PACK_EXACT_REVIEW: Disposition.REVIEW_PREPARED,
}
_NONEXACT = {
    Observation.UNSTABLE: Disposition.HOLD_UNCERTAIN,
    Observation.UNAVAILABLE: Disposition.HOLD_UNCERTAIN,
    Observation.MISSING_ANCHOR: Disposition.HOLD_PAIR,
    Observation.MISSING_LEDGER: Disposition.HOLD_PAIR,
    Observation.RESIDUAL_TEMP: Disposition.HOLD_PAIR,
    Observation.INVALID_ANCHOR: Disposition.HOLD_PAIR,
    Observation.INVALID_LEDGER: Disposition.HOLD_PAIR,
    Observation.INCOMPLETE_LEDGER: Disposition.HOLD_PAIR,
    Observation.LIMIT_EXCEEDED: Disposition.HOLD_PAIR,
    Observation.LEDGER_BEHIND: Disposition.HOLD_PAIR,
    Observation.TIP_CONFLICT: Disposition.HOLD_PAIR,
    Observation.UNANCHORED_EXTENSION: Disposition.HOLD_PAIR,
}


def decide(observation):
    """Classify a typed model result; reject malformed/impossible pairs.

    This does not authenticate Result or bind it to a physical namespace.
    A syntactically valid forged or stale Result is still advisory only.
    No ACK provenance input is accepted; no operation can be authorized.
    """
    if (type(observation) is not Result or
            type(observation.pair) is not Observation or
            type(observation.verdict) is not Verdict or
            observation.authority != "NONE"):
        raise InvalidIntent("invalid recovery observation")
    pair, verdict = observation.pair, observation.verdict
    if pair is Observation.EXACT_OBSERVED_ONLY:
        disposition = _EXACT.get(verdict)
    elif verdict is Verdict.PAIR_NOT_EXACT:
        disposition = _NONEXACT.get(pair)
    else:
        disposition = None
    if disposition is None:
        raise InvalidIntent("inconsistent recovery observation")
    return Decision(pair, verdict, disposition)
