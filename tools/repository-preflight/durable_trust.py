"""R1-C.3c.6c.4 bounded restart admission contract, NOT durable storage.

A separately provisioned, authenticated, current external witness is an
explicit assumption. A distinct identifier alone does not prove rollback
independence. No fsync, remote CAS, TPM, signature, lease or executor.
"""
from dataclasses import dataclass
from enum import Enum, auto
import hashlib

from anchor_framing import Identity
from checkpoint_provider import MAX_HISTORY, wire
from integrated_pack_observation import canonical
from intent_framing import Anchor, FRAME_BYTES, ScanState, scan
from recovery_proposal import TrustedCheckpoint, counter, require, valid_binding
from intent_model import Binding

DOMAIN = b"ChunkShift.DurableTrustLab.v1\0"


def positive(value):
    return counter(value) and value > 0


def domain_id(value):
    return canonical(value) and value != "00"*32


@dataclass(frozen=True)
class Provision:
    identity: Identity
    binding: Binding
    suite: int
    repository_domain: str
    source_domain: str
    witness_domain: str
    independent: bool
    authenticated_current: bool

    def __post_init__(self):
        require(type(self.identity) is Identity and valid_binding(self.binding) and
                type(self.suite) is int and self.suite in (1, 2) and
                all(domain_id(x) for x in (self.repository_domain,self.source_domain,
                                           self.witness_domain)) and
                type(self.independent) is bool and type(self.authenticated_current) is bool,
                "invalid trust provision")


@dataclass(frozen=True)
class Stored:
    generation: int
    history: bytes

    def __post_init__(self):
        require(positive(self.generation) and type(self.history) is bytes and
                len(self.history) <= MAX_HISTORY, "invalid source extent or generation")


@dataclass(frozen=True)
class Witness:
    domain: str
    generation: int
    commitment: str

    def __post_init__(self):
        require(domain_id(self.domain) and positive(self.generation) and
                canonical(self.commitment), "invalid witness")


def topology(p):
    require(type(p) is Provision and p.independent and p.authenticated_current and
            p.witness_domain not in (p.repository_domain,p.source_domain),
            "independent current witness not qualified")


def derive(p, stored):
    require(type(p) is Provision and type(stored) is Stored, "missing source")
    parsed=scan(stored.history,p.identity.ledger)
    require(parsed.state is ScanState.UNANCHORED, "invalid source history")
    cp=TrustedCheckpoint(p.identity,p.binding,p.suite,
                         Anchor(p.identity.ledger,len(parsed.records),parsed.tip))
    # Lab-only commitment. All context is bound, not just the generation.
    # A hash is not an authenticated witness or a proof of freshness.
    fields=dict(repository=p.identity.repository.hex(),ledger=p.identity.ledger.hex(),
                transaction=p.binding.transaction,pack=p.binding.pack,digest=p.binding.digest,
                length=p.binding.length,suite=p.suite,repository_domain=p.repository_domain,
                source_domain=p.source_domain,witness_domain=p.witness_domain,
                generation=stored.generation,count=cp.anchor.count,tip=cp.anchor.tip.hex(),
                history_sha256=hashlib.sha256(stored.history).hexdigest())
    commitment=hashlib.sha256(DOMAIN+wire(fields)).hexdigest()
    return cp,Witness(p.witness_domain,stored.generation,commitment)


def admit(p, stored, witness):
    """One-point modeled restart admission. Exact current seal, not a floor.

    Never initialize, update or repair the witness from local readback.
    Even a matching source is not proof of an observed Repository or ACK.
    """
    topology(p)
    require(type(witness) is Witness and witness.domain==p.witness_domain,
            "missing or foreign witness")
    require(type(stored) is Stored,"missing source")
    require(stored.generation==witness.generation,"source generation differs")
    cp,want=derive(p,stored)
    require(want==witness,"source commitment differs")
    return cp


class Cut(Enum):
    BEFORE_LOCAL=auto()
    AFTER_LOCAL=auto()
    AFTER_WITNESS=auto()
    AFTER_ACK=auto()


@dataclass(frozen=True)
class Outcome:
    source: Stored
    witness: Witness
    ack_returned: bool


def advance(p, source, current, expected, extension, cut):
    """Pure bounded single-append fault experiment, not an actual CAS.

    The expected seal must equal the independently current witness. Model
    atomic source persistence before atomic independent witness CAS. No
    concurrent writer, torn write or continuation after an ambiguous cut.
    The input extension is owner-provisioned, never read from Repository.
    """
    require(type(cut) is Cut and type(expected) is Witness and expected==current,
            "witness CAS conflict")
    admit(p,source,current)
    require(type(extension) is bytes and len(extension)==len(source.history)+FRAME_BYTES
            and extension.startswith(source.history),"not one strict history extension")
    require(positive(source.generation+1),"generation exhausted")
    new=Stored(source.generation+1,extension)
    _,new_witness=derive(p,new)
    if cut is Cut.BEFORE_LOCAL:
        return Outcome(source,current,False)
    if cut is Cut.AFTER_LOCAL:
        return Outcome(new,current,False)
    return Outcome(new,new_witness,cut is Cut.AFTER_ACK)
