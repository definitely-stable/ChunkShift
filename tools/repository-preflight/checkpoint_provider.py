"""Independent live host checkpoint contract (tools only, no durable trust).

The caller trusts the provisioned host and its private channel. Challenges
bind replies to requests, not to an untrusted transport or a malicious host.
No production API, filesystem mutation, restart recovery or execution right.
"""
from dataclasses import dataclass
import json
import secrets

from anchor_framing import Identity
from integrated_pack_observation import canonical
from intent_framing import Anchor, FRAME_BYTES, ScanState, scan
from intent_model import Binding, InvalidIntent
from recovery_proposal import (Scope, Session, TrustedCheckpoint, counter,
                               require, valid_binding)

MAX_HISTORY = 8 * FRAME_BYTES
MAX_MESSAGE = 4096


def wire(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def parse(raw):
    require(type(raw) is bytes and 0 < len(raw) <= MAX_MESSAGE, "invalid provider extent")
    try:
        value = json.loads(raw.decode("ascii"))
        require(wire(value) == raw, "noncanonical provider message")
    except (ValueError, UnicodeError, RecursionError, TypeError) as exc:
        raise InvalidIntent("invalid provider message") from exc
    return value


def shape(value, keys):
    require(type(value) is dict and set(value) == set(keys), "invalid provider shape")


def hex32(value):
    require(canonical(value), "invalid provider identity")
    return bytes.fromhex(value)


def checkpoint_fields(cp):
    return dict(repository=cp.identity.repository.hex(), ledger=cp.identity.ledger.hex(),
                binding=cp.binding.__dict__, suite=cp.suite, count=cp.anchor.count,
                tip=cp.anchor.tip.hex())


def parse_checkpoint(value):
    shape(value, ("repository", "ledger", "binding", "suite", "count", "tip"))
    shape(value["binding"], ("transaction", "pack", "digest", "length"))
    identity = Identity(hex32(value["repository"]), hex32(value["ledger"]))
    binding = Binding(**value["binding"])
    return TrustedCheckpoint(identity, binding, value["suite"],
                             Anchor(identity.ledger, value["count"], hex32(value["tip"])))


@dataclass(frozen=True)
class Version:
    epoch: str
    generation: int
    checkpoint: TrustedCheckpoint


class HostAuthority:
    """Single live host's independent, bounded append-only source.

    Initial history and subsequent extension come only from the host owner.
    The host must know they are authoritative independently of Repository.
    Never load observed Anchor/Ledger. Version starts at one, not a persisted
    generation; an epoch is not a durable fencing token.
    """
    def __init__(self, identity, binding, suite, epoch, history):
        require(type(identity) is Identity and valid_binding(binding) and
                type(suite) is int and suite in (1, 2) and canonical(epoch),
                "invalid host provisioning")
        self._identity, self._binding, self._suite = identity, binding, suite
        self._epoch = epoch
        self._history = history
        self._version = Version(epoch, 1, self._derive(history))

    def _derive(self, history):
        require(type(history) is bytes and len(history) <= MAX_HISTORY,
                "invalid host history extent")
        parsed = scan(history, self._identity.ledger)
        require(parsed.state is ScanState.UNANCHORED, "invalid host history")
        return TrustedCheckpoint(self._identity, self._binding, self._suite,
                                 Anchor(self._identity.ledger, len(parsed.records), parsed.tip))

    @property
    def version(self):
        return self._version

    def advance(self, expected, history):
        require(counter(expected) and expected == self._version.generation,
                "host CAS conflict")
        require(type(history) is bytes and len(self._history) < len(history) <= MAX_HISTORY and
                history.startswith(self._history), "not a strict host history extension")
        cp = self._derive(history)
        generation = expected + 1
        require(counter(generation), "host generation exhausted")
        self._history = history
        self._version = Version(self._epoch, generation, cp)
        return self._version

    def read(self, raw):
        request = parse(raw)
        shape(request, ("op", "challenge"))
        require(request["op"] == "read" and canonical(request["challenge"]),
                "invalid read request")
        v = self._version
        return wire(dict(epoch=v.epoch, generation=v.generation, challenge=request["challenge"],
                         checkpoint=checkpoint_fields(v.checkpoint)))


class _Linear:
    def __copy__(self):
        raise InvalidIntent("provider lifecycle cannot be copied")

    def __deepcopy__(self, memo):
        raise InvalidIntent("provider lifecycle cannot be copied")

    def __reduce_ex__(self, protocol):
        raise InvalidIntent("provider lifecycle cannot be serialized")


class Reader(_Linear):
    """Pinned trusted transport, monotonic watermark and single read per nonce."""
    def __init__(self, transport, *, identity, binding, suite, epoch, floor):
        require(not hasattr(self, "_closed"), "reader cannot be reinitialized")
        require(callable(transport) and type(identity) is Identity and valid_binding(binding) and
                type(suite) is int and suite in (1, 2) and canonical(epoch) and
                counter(floor) and floor >= 1, "invalid provider admission")
        self._transport = transport
        self._identity, self._binding, self._suite = identity, binding, suite
        self._epoch, self._floor = epoch, floor
        self._last = None
        self._closed = False
        # This reader is single-session, with at most three attempted reads.
        # Bounded history also detects accidental repeated challenges.
        self._challenges = set()

    def close(self):
        self._closed = True

    def read(self):
        require(not self._closed and len(self._challenges) < 3, "provider reader closed or exhausted")
        try:
            challenge = secrets.token_hex(32)
            require(challenge not in self._challenges, "repeated challenge")
            self._challenges.add(challenge)
            reply = parse(self._transport(wire(dict(op="read", challenge=challenge))))
            shape(reply, ("epoch", "generation", "challenge", "checkpoint"))
            require(reply["challenge"] == challenge and reply["epoch"] == self._epoch,
                    "provider challenge or epoch mismatch")
            generation = reply["generation"]
            require(counter(generation) and generation >= self._floor,
                    "provider generation below trusted floor")
            cp = parse_checkpoint(reply["checkpoint"])
            require((cp.identity, cp.binding, cp.suite) ==
                    (self._identity, self._binding, self._suite), "provider binding mismatch")
            version = Version(self._epoch, generation, cp)
            if self._last is not None:
                last = self._last
                require(generation >= last.generation, "provider generation regressed")
                if generation == last.generation:
                    require(version == last, "provider equivocated at same generation")
                else:
                    require(cp.anchor.count > last.checkpoint.anchor.count,
                            "provider generation advanced without history extension")
            self._last = version
            return version
        except BaseException:
            self.close()
            raise


class ProviderSession(_Linear):
    """Advisory proposal with three live reads, one fixed provider epoch.

    The final read is the freshness linearization point of the receipt.
    No guarantee after that point, no atomicity with filesystem execution.
    The #576 lease and sample assumptions remain unchanged.
    """
    def __init__(self, reader, *, lease_id, revision, ordinal_floor):
        require(not hasattr(self, "_state"), "provider session cannot be reinitialized")
        require(type(reader) is Reader and canonical(lease_id) and
                counter(revision) and counter(ordinal_floor), "invalid provider session")
        self._reader = reader
        self._args = dict(lease_id=lease_id, revision=revision, ordinal_floor=ordinal_floor)
        self._state = "new"
        self._version = self._session = self._token = None

    @property
    def state(self):
        return self._state

    def revoke(self):
        self._state = "closed"
        if self._session is not None:
            self._session.revoke()
        self._reader.close()
        self._session = self._token = self._version = None

    def issue(self, sample, scope):
        if self._state != "new":
            self.revoke()
            raise InvalidIntent("provider session already used")
        self._state = "closed"
        try:
            self._version = self._reader.read()
            self._session = Session(self._version.checkpoint, **self._args)
            self._token = self._session.issue(sample, scope)
            self._state = "pending"
            return self._token
        except BaseException:
            self.revoke()
            raise

    def consume(self, token, fresh, scope):
        try:
            require(self._state == "pending" and token is self._token and
                    type(scope) is Scope, "foreign or reused provider proposal")
            self._state = "closed"
            require(self._reader.read() == self._version, "provider changed before validation")
            receipt = self._session.consume(token, fresh, scope)
            require(self._reader.read() == self._version, "provider changed during validation")
            require(receipt.authority == "NONE" and receipt.ack_status == "UNKNOWN",
                    "unexpected recovery authority")
            return receipt
        finally:
            self.revoke()
