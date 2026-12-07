"""Tools-only snapshot restore observations. Never authorize recovery or re-pin."""
from dataclasses import dataclass
import hashlib
import re
from pathlib import Path

from durable_trust import Witness
from etcd_witness import KEY, Snapshot, decode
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



def restore_log(raw, snapshot_path, data_dir, revision, bump):
    """Pinned etcdutl 3.6.17 zap console grammar, not arbitrary JSON or substring.
    
    Check every line's framing and decode structured fields with duplicate-key
    rejection. bbolt may add a logger name and unstructured diagnostic text.
    """
    require(type(raw) is bytes and 0 < len(raw) <= 65536 and
            type(bump) is bool and valid_number(revision), "invalid restore log extent")
    try:
        lines = raw.decode("utf-8").splitlines()
    except UnicodeError:
        require(False, "invalid restore log encoding")
    rows = []
    for line in lines:
        fields = line.split("\t")
        require(4 <= len(fields) <= 6 and
                re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z", fields[0]) is not None
                and fields[1] in ("debug", "info", "warn"), "invalid etcdutl console framing")
        tail = fields[2:]
        if len(tail) >= 3 and tail[0] == "bbolt":
            tail = tail[1:]
        require(len(tail) in (2, 3) and
                re.fullmatch(r"[\w./@-]+\.go:\d+", tail[0]) is not None and
                bool(tail[1]), "invalid etcdutl console caller or message")
        details = decode(tail[2].encode("utf-8")) if len(tail) == 3 else {}
        require("msg" not in details and "caller" not in details,
                "conflicting etcdutl console fields")
        rows.append(dict(caller=tail[0], msg=tail[1], **details))
    selected = [r for r in rows if r["msg"] in ("restoring snapshot", "restored snapshot",
                         "bumping latest revision", "marking revision compacted")]
    expected = ["restoring snapshot"] + (["bumping latest revision", "marking revision compacted"]
                                          if bump else []) + ["restored snapshot"]
    require([r["msg"] for r in selected] == expected and
            all(r["caller"].startswith("snapshot/v3_snapshot.go:") for r in selected),
            "missing, duplicate, reordered or foreign restore marker")
    for row in (selected[0], selected[-1]):
        require(row.get("path") == str(snapshot_path) and row.get("data-dir") == str(data_dir) and
                row.get("wal-dir") == str(data_dir / "member" / "wal") and
                row.get("snap-dir") == str(data_dir / "member" / "snap"),
                "restore marker path differs")
    if bump:
        first, second = selected[1:3]
        require(all(type(v) is int for v in (first.get("latest-revision"),
                    first.get("bump-amount"), first.get("new-latest-revision"), second.get("revision"))) and
                first["latest-revision"] == revision and first["bump-amount"] == BUMP and
                first["new-latest-revision"] == revision + BUMP and second["revision"] == revision + BUMP,
                "revision bump markers differ")
    return selected



def corrupt_checksum_refusal(raw, payload_sha256):
    """Match actual etcdutl checksum failure to exactly the injected bit flip."""
    require(type(raw) is bytes and 0 < len(raw) <= 65536 and
            type(payload_sha256) is str and re.fullmatch(r"[0-9a-f]{64}", payload_sha256) is not None,
            "invalid checksum refusal evidence")
    matches = [re.fullmatch(rb"Error: expected sha256 \[([0-9 ]+)\], got \[([0-9 ]+)\]", line)
               for line in raw.splitlines()]
    require(len(matches) > 0 and matches[-1] is not None and
            sum(m is not None for m in matches) == 1, "not exact checksum restore refusal")
    try:
        trailer, payload = (bytes(int(v) for v in group.split()) for group in matches[-1].groups())
    except ValueError:
        require(False, "invalid checksum byte array")
    require(len(trailer) == len(payload) == 32 and payload.hex() == payload_sha256 and
            trailer[:-1] == payload[:-1] and trailer[-1] == (payload[-1] ^ 1),
            "checksum refusal does not match injected corruption")
