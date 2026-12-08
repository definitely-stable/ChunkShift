"""Tools-only fixed 3-of-4 witness certificate verifier; not consensus."""
from dataclasses import asdict, dataclass
import base64
import hashlib
from pathlib import Path
import re
import subprocess
import tempfile

from checkpoint_provider import wire, shape
from durable_trust import domain_id
from external_anchor import Record, signature
from recovery_proposal import require

POLICY_DOMAIN = b"ChunkShift.QuorumPolicyLab.v1\0"
VOTE_DOMAIN = b"ChunkShift.QuorumVoteLab.v1\0"
N, Q = 4, 3


def public_key_snapshot(public):
    """Read once; both pinning and verification consume the same canonical DER.

    This is not a filesystem isolation guarantee against the trusted supervisor.
    """
    require(type(public) is type(Path()) and public.is_file() and not public.is_symlink(),
            "invalid public key path")
    with public.open("rb") as source:
        pem = source.read(1025)
    require(0 < len(pem) <= 1024, "public key extent")
    result = subprocess.run(["openssl", "pkey", "-pubin", "-outform", "DER"],
                            input=pem, capture_output=True, timeout=10)
    # Exact Ed25519 SubjectPublicKeyInfo (RFC8410): absent parameters, 32-byte key.
    require(result.returncode == 0 and len(result.stdout) == 44 and
            result.stdout[:12] == bytes.fromhex("302a300506032b6570032100"),
            "not Ed25519 public key")
    return result.stdout


def fingerprint(public):
    return hashlib.sha256(public_key_snapshot(public)).hexdigest()


@dataclass(frozen=True)
class Policy:
    members: tuple
    scope: str

    def __post_init__(self):
        require(type(self.members) is tuple and len(self.members)==N and
                all(domain_id(x) for x in self.members) and len(set(self.members))==N and
                domain_id(self.scope), "invalid quorum policy")

    @property
    def digest(self):
        return hashlib.sha256(POLICY_DOMAIN+wire(dict(members=self.members,scope=self.scope,
                                                    threshold=Q))).hexdigest()


def provision(publics, scope):
    require(type(publics) is tuple and len(publics)==N,"invalid public inventory")
    return Policy(tuple(fingerprint(p) for p in publics),scope)


def vote_body(policy, member, record, challenge):
    require(type(policy) is Policy and type(member) is int and 0<=member<N and
            type(record) is Record and record.cluster==policy.scope and domain_id(challenge),
            "invalid vote context")
    return dict(policy=policy.digest,member=member,record=asdict(record),challenge=challenge)


def sign_vote(private, policy, member, record, challenge):
    body=vote_body(policy,member,record,challenge)
    return dict(body=body,signature=signature(private,VOTE_DOMAIN+wire(body)).hex())


def verify_vote(policy, publics, record, challenge, vote):
    require(type(publics) is tuple and len(publics)==N,"invalid public inventory")
    shape(vote,("body","signature"))
    body=vote["body"]
    shape(body,("policy","member","record","challenge"))
    member=body["member"]
    expected=vote_body(policy,member,record,challenge)
    # Python equality alone accepts True == 1 and 1.0 == 1. Bind exact
    # canonical bytes, and reject mismatched nested types before serialization.
    shape(body["record"],tuple(expected["record"]))
    require(all(type(body["record"][k]) is type(value)
                for k,value in expected["record"].items()),"vote record type differs")
    require(body==expected and wire(body)==wire(expected),"vote binding differs")
    text=vote["signature"]
    require(type(text) is str and re.fullmatch(r"[0-9a-f]{128}",text) is not None,
            "invalid vote signature")
    der=public_key_snapshot(publics[member])
    require(hashlib.sha256(der).hexdigest()==policy.members[member],"unpinned witness key")
    # OpenSSL verification uses a private temporary copy made from the exact
    # pinned DER, never a second read of the caller-controlled path.
    with tempfile.TemporaryDirectory() as tmp:
        pinned=Path(tmp)/"public.pem"
        pinned.write_bytes(b"-----BEGIN PUBLIC KEY-----\n"+
                           base64.b64encode(der)+b"\n-----END PUBLIC KEY-----\n")
        signature(pinned,VOTE_DOMAIN+wire(expected),bytes.fromhex(text))
    return member


def certificate(policy, publics, record, challenge, votes):
    """Fixed threshold; reject duplicates, mixtures, and any invalid extra vote."""
    require(type(votes) in (list,tuple) and Q<=len(votes)<=N,"insufficient quorum")
    ids=tuple(verify_vote(policy,publics,record,challenge,v) for v in votes)
    require(len(set(ids))==len(ids),"duplicate witness")
    return tuple(sorted(ids))
