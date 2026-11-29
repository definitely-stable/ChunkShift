"""R1-C.3b.2: executable ordering model, not a durable anchor implementation.

Assume one serialized writer and an independently provisioned authority with
atomic compare-and-advance and a fresh read. No local file establishes that
assumption; joint rollback of all trust sources is outside the guarantee.
"""
from enum import Enum, auto

from intent_model import Binding, Effect, InvalidIntent, Kind, Record, Verdict
from intent_framing import Anchor, FRAME_BYTES, ScanState, encode_history, genesis, recover_bytes, scan


class AppendEffect(Enum):
    ACK = auto()
    LOST_BEFORE = auto()
    TORN = auto()
    LOST_AFTER = auto()


class Authority:
    """Abstract external authority. Missing is not a new virgin allocation."""
    def __init__(self, ledger_id):
        self._genesis = Anchor(ledger_id, 0, genesis(ledger_id))
        self._current = None
        self._bootstrap_attempted = False
        self._unavailable = False

    @property
    def ledger_id(self):
        return self._genesis.ledger_id

    def read(self):
        return None if self._unavailable else self._current

    def establish(self, image, effect):
        # Constructor represents independent allocation of a fresh identity,
        # not discovery of an existing directory or a missing anchor file.
        if (self._bootstrap_attempted or self._unavailable or
                type(image) is not bytes or image != b"" or type(effect) is not Effect):
            raise InvalidIntent("not an authorized virgin bootstrap")
        self._bootstrap_attempted = True
        if effect is not Effect.LOST_BEFORE:
            self._current = self._genesis
        return effect is Effect.ACK

    def lose(self):
        self._unavailable = True

    def _advance(self, expected, proposed, effect):
        if (type(effect) is not Effect or type(expected) is not Anchor or
                type(proposed) is not Anchor or self.read() != expected or
                expected.ledger_id != self.ledger_id or
                proposed.ledger_id != self.ledger_id or proposed.count != expected.count + 1):
            raise InvalidIntent("anchor compare-and-advance rejected")
        if effect is not Effect.LOST_BEFORE:
            self._current = proposed
        return effect is Effect.ACK


class Image:
    """Symbolic surviving bytes; mutable only to model writes and faults."""
    def __init__(self, data=b""):
        if type(data) is not bytes:
            raise InvalidIntent("immutable image bytes required")
        self.data = data


def recover_current(image, authority, binding, observation, *, owned):
    """Only a positive fresh authority read may supply the trusted anchor."""
    anchor = authority.read()
    if anchor is None:
        return Verdict.QUARANTINE
    return recover_bytes(image.data, authority.ledger_id, binding, observation,
                         trusted_anchor=anchor, owned=owned)


class Attempt:
    """One live private preparation, no restart/resume or automatic retry."""
    def __init__(self, image, authority, binding):
        if type(binding) is not Binding:
            raise InvalidIntent("invalid binding")
        self.image, self.authority, self.binding = image, authority, binding
        self.phase = "new"
        self._pending = None
        self._acknowledged = None

    def _require(self, phase):
        if self.phase != phase:
            raise InvalidIntent("invalid or stopped attempt phase")

    def _stop(self):
        self.phase = "stopped"
        self._pending = None

    def _append(self, kind, effect, cut):
        self._stop()
        if (type(effect) is not AppendEffect or
                (effect is AppendEffect.TORN and
                 (type(cut) is not int or not 0 < cut < FRAME_BYTES)) or
                (effect is not AppendEffect.TORN and cut is not None)):
            raise InvalidIntent("invalid append outcome")
        current = self.authority.read()
        if current is None or (kind is Kind.PREPARED and current != self._acknowledged):
            raise InvalidIntent("no current acknowledged anchor")
        observed = scan(self.image.data, self.authority.ledger_id, trusted_anchor=current)
        if observed.state is not ScanState.ANCHORED:
            raise InvalidIntent("unanchored starting image")
        data, proposed = encode_history(self.authority.ledger_id,
                                        observed.records + (Record(kind, self.binding),))
        if data[:-FRAME_BYTES] != self.image.data:
            raise InvalidIntent("append would replace history")
        if effect is AppendEffect.TORN:
            self.image.data += data[-FRAME_BYTES:][:cut]
        elif effect in (AppendEffect.ACK, AppendEffect.LOST_AFTER):
            self.image.data = data
        if effect is AppendEffect.ACK:
            # ACK abstracts successful append, flush and exact closed readback.
            # Do not infer this acknowledgement merely from surviving bytes.
            self._pending = (current, proposed, data, kind)
            self.phase = "anchor-pending"

    def start_intent(self, effect, *, cut=None):
        self._require("new")
        self._append(Kind.INTENT, effect, cut)

    def confirm_anchor(self, effect):
        self._require("anchor-pending")
        current, proposed, data, kind = self._pending
        self._stop()
        # Compare the same complete bytes at the modeled stable boundary.
        if (self.image.data != data or
                scan(self.image.data, self.authority.ledger_id,
                     trusted_anchor=proposed).state is not ScanState.ANCHORED):
            raise InvalidIntent("append observation changed before anchor")
        if self.authority._advance(current, proposed, effect):
            self._acknowledged = proposed
            self.phase = "intent-ack" if kind is Kind.INTENT else "prepared-ack"

    def create(self):
        self._require("intent-ack")
        self._stop()
        current = self.authority.read()
        if (current != self._acknowledged or current is None or
                scan(self.image.data, self.authority.ledger_id,
                     trusted_anchor=current).state is not ScanState.ANCHORED):
            raise InvalidIntent("intent acknowledgement no longer current")
        self.phase = "created"

    def start_prepared(self, *, complete, effect, cut=None):
        self._require("created")
        if complete is not True:
            self._stop()
            return
        self._append(Kind.PREPARED, effect, cut)

    def crash(self):
        self._stop()
