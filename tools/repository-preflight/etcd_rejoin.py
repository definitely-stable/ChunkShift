"""Bounded retained-directory and same-member rejoin oracle, lab-only."""
import hashlib
import json
import os
from pathlib import Path
import stat

MAX_ENTRIES = 64
MAX_BYTES = 256 * 1024 * 1024
FIELDS = {"endpoint", "cluster", "member", "leader", "term", "revision", "committed", "applied"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def inventory(root):
    """Only called on an owned, stopped member; never read a live backend.

    Compare identity, bounded extent and digest across the offline interval.
    No WAL or DB bytes are exported; this is not a durability guarantee.
    """
    require(os.name == "posix" and hasattr(os, "O_NOFOLLOW"), "POSIX inventory only")
    root = Path(root)
    rows = []
    total = 0

    def identity(st):
        return (st.st_dev, st.st_ino, st.st_mode, st.st_nlink, st.st_size,
                st.st_mtime_ns, st.st_ctime_ns)

    def visit(path):
        nonlocal total
        require(len(rows) < MAX_ENTRIES, "data directory inventory extent")
        before = path.lstat()
        base = dict(path=path.relative_to(root).as_posix(), device=before.st_dev,
                    inode=before.st_ino, mode=stat.S_IMODE(before.st_mode))
        if stat.S_ISDIR(before.st_mode):
            rows.append(dict(base, kind="directory"))
            with os.scandir(path) as entries:
                children = []
                for entry in entries:
                    require(len(children) < MAX_ENTRIES, "directory extent")
                    children.append(Path(entry.path))
            children.sort(key=lambda p: p.name)
            for child in children:
                visit(child)
        else:
            require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1,
                    "nonregular or linked retained data entry")
            require(0 <= before.st_size <= MAX_BYTES - total, "retained data extent")
            total += before.st_size
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as f:
                opened = os.fstat(f.fileno())
                require(identity(opened) == identity(before), "retained entry changed at open")
                digest = hashlib.sha256()
                remaining = before.st_size
                while remaining:
                    chunk = f.read(min(remaining, 1024 * 1024))
                    require(bool(chunk), "retained file shortened")
                    digest.update(chunk)
                    remaining -= len(chunk)
                require(not f.read(1) and identity(os.fstat(f.fileno())) == identity(opened), "retained file changed")
            rows.append(dict(base, kind="file", size=before.st_size, sha256=digest.hexdigest()))
        require(identity(path.lstat()) == identity(before), "retained entry changed while sampled")

    require(stat.S_ISDIR(root.lstat().st_mode), "missing retained directory")
    visit(root)
    files = {r["path"] for r in rows if r["kind"] == "file" and r["size"] > 0}
    require("member/snap/db" in files and any(p.startswith("member/wal/") and p.endswith(".wal")
            for p in files), "original backend or WAL missing")
    return rows


def sample(rows, count, revision):
    require(type(rows) is list and len(rows) == count, "invalid voter count")
    for r in rows:
        require(type(r) is dict and set(r) == FIELDS and type(r["endpoint"]) is str and
                all(type(r[k]) is int and 0 < r[k] < (1 << 64) for k in FIELDS - {"endpoint"}) and
                r["revision"] == revision and r["applied"] <= r["committed"], "invalid voter evidence")
    by_endpoint = {r["endpoint"]: r for r in rows}
    require(len(by_endpoint) == count and len({r["member"] for r in rows}) == count,
            "duplicate member or endpoint")
    common = {(r["cluster"], r["leader"], r["term"]) for r in rows}
    require(len(common) == 1 and rows[0]["leader"] in {r["member"] for r in rows},
            "voters disagree on leader or term")
    return by_endpoint, next(iter(common))


def same_member(previous, current):
    require((previous["endpoint"], previous["cluster"], previous["member"]) ==
            (current["endpoint"], current["cluster"], current["member"]) and
            all(current[k] >= previous[k] for k in ("term", "revision", "committed", "applied")),
            "member identity or progress regressed")


def rejoined(original, survivors, current, removed, *, before_revision, revision):
    """Exact original membership, new leader preserved, and applied barrier.

    Prior samples are accepted maintenance diagnostics, not KV freshness.
    Caller must independently perform exact linearizable reads afterwards.
    """
    old, (cluster, old_leader, old_term) = sample(original, 3, before_revision)
    live, (live_cluster, leader, term) = sample(survivors, 2, revision)
    now, actual = sample(current, 3, revision)
    require(removed in old and old[removed]["member"] == old_leader and
            set(live) == set(old) - {removed} and set(now) == set(old) and
            live_cluster == cluster and term > old_term and leader != old_leader and
            actual == (cluster, leader, term) and revision > before_revision,
            "unexpected cluster, leadership or membership transition")
    for endpoint in live:
        same_member(old[endpoint], live[endpoint])
        same_member(live[endpoint], now[endpoint])
    same_member(old[removed], now[removed])
    barrier = max(r["committed"] for r in live.values())
    require(now[removed]["applied"] >= barrier, "rejoining member below applied barrier")
    return dict(member=now[removed]["member"], leader=leader, term=term,
                barrier=barrier, applied=now[removed]["applied"], revision=revision)


MAX_LOG_BYTES = 4 * 1024 * 1024


def restart_marker(raw, original, data_dir, release):
    """Pinned startup log must identify a resumed member, not bootstrap."""
    require(type(raw) is bytes and 0 < len(raw) <= MAX_LOG_BYTES, "restart log extent")
    def unique(pairs):
        result = {}
        for k, v in pairs:
            require(k not in result, "duplicate restart log field")
            result[k] = v
        return result
    logs = [json.loads(line, object_pairs_hook=unique) for line in raw.splitlines()]
    require(all(type(r) is dict and type(r.get("msg")) is str and
                r.get("level") not in ("panic", "fatal", "dpanic") for r in logs),
            "fatal or malformed restart log")
    startup = [i for i, r in enumerate(logs) if r["msg"] == "starting an etcd server"]
    resumed = [i for i, r in enumerate(logs) if r["msg"] == "restarting local member"]
    require(len(startup) == len(resumed) == 1 and startup[0] < resumed[0] and
            not any(r["msg"] == "starting local member" for r in logs),
            "missing existing-member restart markers")
    s, r = logs[startup[0]], logs[resumed[0]]
    require(s.get("member-initialized") is True and s.get("force-new-cluster") is False and
            s.get("data-dir") == data_dir and s.get("etcd-version") == release and
            s.get("initial-cluster-state") == "existing" and
            r.get("local-member-id") == format(original["member"], "x") and
            r.get("cluster-id") == format(original["cluster"], "x") and
            type(r.get("commit-index")) is int and r["commit-index"] >= original["applied"],
            "restart marker identity or retained commit index differs")
    return dict(member=original["member"], cluster=original["cluster"], commit_index=r["commit-index"])
