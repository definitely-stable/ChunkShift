"""Tools-only external anchor contract; no recovery, mutation or lease authority."""
from dataclasses import dataclass, asdict
import hashlib
from pathlib import Path
import subprocess
import tempfile

from checkpoint_provider import wire, parse, shape
from durable_trust import Witness, domain_id, positive, derive, Stored
from recovery_proposal import require

DOMAIN = b"ChunkShift.ExternalAnchorLab.v1\0"
ZERO = "00"*32
MAX_RECORDS = 8


@dataclass(frozen=True)
class Record:
    repository: str
    ledger: str
    domain: str
    cluster: str
    generation: int
    fence: int
    commitment: str
    previous: str

    def __post_init__(self):
        require(all(domain_id(v) for v in (self.repository,self.ledger,self.domain,self.cluster,self.commitment))
                and positive(self.generation) and positive(self.fence) and
                (self.previous == ZERO or domain_id(self.previous)), "invalid external anchor record")


def record_digest(r):
    require(type(r) is Record, "invalid record")
    return hashlib.sha256(DOMAIN + wire(asdict(r))).hexdigest()


def decode_record(row):
    shape(row, Record.__dataclass_fields__)
    return Record(**row)


def transition(old, new):
    require(type(new) is Record, "invalid next record")
    if old is None:
        require(new.generation == new.fence == 1 and new.previous == ZERO, "not explicit genesis")
    else:
        require(type(old) is Record and
                (new.repository,new.ledger,new.domain,new.cluster) ==
                (old.repository,old.ledger,old.domain,old.cluster) and
                new.generation == old.generation+1 and new.fence == old.fence+1 and
                new.previous == record_digest(old) and new.commitment != old.commitment,
                "anchor transition conflict")


def parse_log(raw):
    require(type(raw) is bytes and 0 < len(raw) <= 32768 and raw.endswith(b"\n"), "invalid log extent")
    lines = raw[:-1].split(b"\n")
    require(0 < len(lines) <= MAX_RECORDS, "invalid log count")
    records = []
    for line in lines:
        r = decode_record(parse(line))
        transition(records[-1] if records else None,r)
        records.append(r)
    return records


def payload(record, challenge):
    require(type(record) is Record and domain_id(challenge), "invalid challenge")
    return DOMAIN + wire(dict(record=asdict(record), challenge=challenge))


def signature(key, message, sig=None):
    """Real Ed25519 using OpenSSL; files are temporary and bounded."""
    require(type(message) is bytes and len(message) <= 4096, "invalid signature input")
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp)
        (p/"message").write_bytes(message)
        args = ["openssl","pkeyutl","-rawin","-inkey",str(key),"-in",str(p/"message")]
        if sig is None:
            result = subprocess.run(args+["-sign"],capture_output=True,timeout=10)
            require(result.returncode == 0 and len(result.stdout)==64, "anchor signature failed")
            return result.stdout
        require(type(sig) is bytes and len(sig)==64, "invalid signature extent")
        (p/"signature").write_bytes(sig)
        result = subprocess.run(args+["-verify","-pubin","-sigfile",str(p/"signature")],
                                capture_output=True,timeout=10)
        require(result.returncode == 0, "anchor signature invalid")


def verify(public, proof, challenge):
    shape(proof, ("record","challenge","signature"))
    require(domain_id(challenge) and proof["challenge"] == challenge and
            type(proof["signature"]) is str and len(proof["signature"]) == 128,
            "anchor challenge or signature differs")
    try:
        sig = bytes.fromhex(proof["signature"])
    except ValueError:
        require(False,"invalid signature encoding")
    require(sig.hex() == proof["signature"],"noncanonical signature")
    r = decode_record(proof["record"])
    signature(public,payload(r,challenge),sig)
    return r


def gates(p, repo, source, witness, cluster, fence, anchor):
    """Exact state comparison; no inference of physical independence."""
    require(type(anchor) is Record and type(repo) is Stored and type(source) is Stored and
            type(witness) is Witness and positive(fence) and domain_id(cluster),"invalid anchor input")
    want = Witness(anchor.domain,anchor.generation,anchor.commitment)
    return dict(context=(anchor.repository == p.identity.repository.hex() and
                         anchor.ledger == p.identity.ledger.hex() and anchor.domain == p.witness_domain),
                cluster=cluster == anchor.cluster, fence=fence == anchor.fence,
                repository=derive(p,repo)[1] == want, source=derive(p,source)[1] == want,
                witness=witness == want)


def check(p,repo,source,witness,cluster,fence,anchor):
    require(all(gates(p,repo,source,witness,cluster,fence,anchor).values()),"external anchor mismatch")


def quorum_bounds(n,q,f):
    """Intersection only, assuming distinct identities and honest non-equivocation."""
    require(all(type(x) is int for x in (n,q,f)) and 1 <= q <= n <= 8 and 0 <= f < n,
            "invalid quorum parameters")
    return dict(safety=2*q-n>f, availability=q<=n-f)
