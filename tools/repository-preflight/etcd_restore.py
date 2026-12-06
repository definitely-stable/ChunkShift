"""Tools-only snapshot restore observations. Never authorize recovery or re-pin."""
from dataclasses import dataclass
import hashlib
from pathlib import Path

from durable_trust import Witness
from etcd_witness import KEY, Snapshot
from recovery_proposal import require

BUMP = 1000
MAX_SNAPSHOT = 64 * 1024 * 1024
MAX_REVISION = (1 << 63) - 1
FUTURE = (400, 11, "etcdserver: mvcc: required revision is a future revision")
COMPACTED = (400, 11, "etcdserver: mvcc: required revision has been compacted")


def valid_number(x, maximum=MAX_REVISION):
    return type(x) is int and 0 < x <= maximum


@dataclass(frozen=True)
class Observation:
    cluster: int
    revision: int
    snapshot: Snapshot

    def __post_init__(self):
        s = self.snapshot
        require(valid_number(self.cluster, (1 << 64)-1) and valid_number(self.revision) and
                type(s) is Snapshot and type(s.witness) is Witness and type(s.key) is str and KEY.fullmatch(s.key) is not None and
                valid_number(s.created) and valid_number(s.revision) and valid_number(s.version) and
                s.created <= s.revision <= self.revision,
                "invalid restore observation")


def compare(expected, observed):
    """Report each independent gate; matching fields are not freshness authority."""
    require(type(expected) is Observation and type(observed) is Observation and
            expected.snapshot.key == observed.snapshot.key, "foreign or missing restore key")
    return dict(cluster_matches=observed.cluster == expected.cluster,
                revision_floor=observed.revision >= expected.revision,
                exact_seal=observed.snapshot.witness == expected.snapshot.witness,
                exact_key_state=observed.snapshot == expected.snapshot)


def check(expected, observed):
    require(all(compare(expected, observed).values()), "restore observation rejected")


def snapshot_digest(path):
    """etcdctl snapshot includes an appended SHA256 of the database bytes."""
    require(type(path) is type(Path()) and path.is_file() and not path.is_symlink(),
            "invalid snapshot file")
    with path.open("rb") as f:
        raw = f.read(MAX_SNAPSHOT + 1)
    require(32 < len(raw) <= MAX_SNAPSHOT and len(raw) % 512 == 32,
            "invalid snapshot extent or missing checksum")
    payload, trailer = raw[:-32], raw[-32:]
    require(hashlib.sha256(payload).digest() == trailer, "snapshot checksum differs")
    return dict(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest(),
                payload_sha256=trailer.hex())


def status_revision(row, revision):
    require(type(row) is dict and set(row) == {"hash", "revision", "totalKey", "totalSize", "version"} and
            type(row["hash"]) is int and 0 <= row["hash"] < 1 << 32 and
            type(row["revision"]) is int and row["revision"] == revision and
            valid_number(row["totalKey"]) and valid_number(row["totalSize"], MAX_SNAPSHOT) and
            row["version"] == "3.6.0", "snapshot status differs")


def historical_refusal(status, reply, expected):
    require(expected in (FUTURE, COMPACTED) and type(status) is int and status == expected[0] and
            type(reply) is dict and set(reply) <= {"code", "message", "details"} and
            type(reply.get("code")) is int and reply["code"] == expected[1] and
            reply.get("message") == expected[2] and reply.get("details", []) == [],
            "not exact historical revision refusal")
