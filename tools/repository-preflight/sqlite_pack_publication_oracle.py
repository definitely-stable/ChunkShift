"""Independent bounded SQLite immutable-Pack publication oracle; no backend imports."""
import re

from protected_ref_plan import req, command, NONCLAIMS as BASE_NONCLAIMS
from resource_fencing_oracle import initial, expected, invariant
from sqlite_db_sync_eio_oracle import (
    BLOCK, SIZE, CONFIG, canonical, need, result_code, failed,
)

QUALIFICATION = "SQLITE_IMMUTABLE_PACK_PUBLICATION_ONLY"
SUITES = ("blake3", "sha256")
SCENARIOS = (
    "publish-verified",
    "reject-missing-pack",
    "reject-corrupt-pack",
    "reject-digest-mismatch",
    "stale-owner-after-pack-verified",
)
WORKER_MODES = SCENARIOS + ("pinned-read",)
PACK_NAME = "0123456789abcdef0123456789abcdef.prepare"
PACK_BYTES = 65850
NONCLAIMS = dict(
    BASE_NONCLAIMS,
    immutable_pack_publication_only=True,
    advisory_flock_only=True,
    authenticated_principal=False,
    global_index_qualified=False,
    gc_retirement_qualified=False,
    dirty_filesystem_recovery_qualified=False,
    filesystem_replay_qualified=False,
    post_fault_recovery_qualified=False,
    device_persistence_qualified=False,
)

ACTIVATE_A = command("activate", "A")
ACTIVATE_B = command("activate", "B")
PREPARE_GA = command("prepare", "gA")
PUBLISH_OPA = command("normal", req())
RECONCILE_EXACT = command("reconcile", req())
RECONCILE_CHANGED = command("reconcile", dict(req(), owner="B"))
CONFIG_RO = dict(CONFIG, query_only=1)

HEX64 = re.compile(r"^[0-9a-f]{64}$")
CALL = re.compile(r"([a-zA-Z0-9_]+)\((.*)\)\s+= (.*)")
FD = re.compile(r"(\d+)<([^<>]+)>")
FIRST = re.compile(
    r"(close|write|writev|pwrite64|pwritev|pwritev2|fsync|fdatasync|ftruncate|read|readv|pread64|preadv|preadv2|fcntl|fstat|flock|dup|dup2|dup3)\((\d+)(?=[<,)])"
)
MARK = re.compile(r'1(?:<[^>]+>)?, "CS_MARK:([a-z-]+)\\n", (\d+)')
META = {"access", "faccessat", "faccessat2", "stat", "lstat", "statx",
        "newfstatat", "fstatat64", "fstat", "readlink", "readlinkat", "getcwd"}
READ = {"read", "readv", "pread64", "preadv", "preadv2", "fcntl"}
LOCKS = {"F_GETFD", "F_SETFD", "F_GETFL", "F_GETLK", "F_SETLK", "F_SETLKW",
         "F_GETLK64", "F_SETLK64", "F_SETLKW64"}
CWD = r"AT_FDCWD(?:</[A-Za-z0-9_./-]*>)?"


def expected_pub_states():
    s0 = initial()
    after_activate_a, st = expected(s0, ACTIVATE_A["mode"], ACTIVATE_A["arg"])
    need(st == "ACTIVATED", "activate A oracle")
    after_setup, st = expected(after_activate_a, PREPARE_GA["mode"], PREPARE_GA["arg"])
    need(st == "PREPARED", "prepare gA oracle")
    after_publish, st = expected(after_setup, PUBLISH_OPA["mode"], PUBLISH_OPA["arg"])
    need(st == "MODEL_COMMITTED", "publish opA oracle")
    after_gap_setup, st = expected(after_setup, ACTIVATE_B["mode"], ACTIVATE_B["arg"])
    need(st == "ACTIVATED", "activate B oracle")
    for s in (after_activate_a, after_setup, after_publish, after_gap_setup):
        invariant(s)
    return dict(
        after_activate_a=after_activate_a,
        after_setup=after_setup,
        after_publish=after_publish,
        after_gap_setup=after_gap_setup,
    )


def verify_meta(meta, suite, expected_digest=None, expected_pack_id=None):
    need(type(meta) is dict and set(meta) == {
        "candidate", "suite", "pack_file", "pack_id", "pack_digest", "bytes", "frames",
    }, "meta fields")
    need(meta["candidate"] == "gA" and meta["suite"] == suite and suite in SUITES and
         meta["pack_file"] == PACK_NAME and meta["bytes"] == PACK_BYTES and
         type(meta["pack_id"]) is str and HEX64.fullmatch(meta["pack_id"]) is not None and
         type(meta["pack_digest"]) is str and HEX64.fullmatch(meta["pack_digest"]) is not None and
         type(meta["frames"]) is list and len(meta["frames"]) == 2,
         "meta values")
    if expected_digest is not None:
        need(meta["pack_digest"] == expected_digest, "meta digest mismatch")
    if expected_pack_id is not None:
        need(meta["pack_id"] == expected_pack_id, "meta pack_id mismatch")


def verify_inspection(row, expected_accepted, expected_sha256, actual_sha256=None):
    need(type(row) is dict and set(row) == {
        "kind", "accepted", "bytes", "sha256", "expected_sha256",
    }, "inspection fields")
    need(row["kind"] == "inspection" and type(row["accepted"]) is bool and
         row["accepted"] is expected_accepted and row["bytes"] == PACK_BYTES and
         HEX64.fullmatch(row["sha256"]) is not None and
         HEX64.fullmatch(row["expected_sha256"]) is not None and
         row["expected_sha256"] == expected_sha256,
         "inspection verdict mismatch")
    if actual_sha256 is not None:
        need(row["sha256"] == actual_sha256, "inspection actual sha256 mismatch")


def verify_build_complete(row, expected_sha256):
    need(type(row) is dict and set(row) == {
        "kind", "state", "sha256", "writer_closed", "reader_closed", "parent_closed",
    }, "build complete fields")
    need(row["kind"] == "complete" and row["state"] == "ExperimentalPackPrepared" and
         row["sha256"] == expected_sha256 and row["writer_closed"] is True and
         row["reader_closed"] is True and row["parent_closed"] is True,
         "build complete verdict mismatch")


def parse_pub_trace(raw, directory, mode):
    need(mode in WORKER_MODES and re.fullmatch(r"/[A-Za-z0-9_./-]+", directory) is not None
         and not directory.endswith("/"), "trace identity")
    need(len(raw) <= 4 * 1024 * 1024, "trace cap")
    db = directory + "/resource.db"
    journal = db + "-journal"
    objects = {directory: "directory", db: "db", journal: "journal"}
    events = []
    active = {}
    for line in raw.splitlines():
        if line.startswith(("dup(", "dup2(", "dup3(")):
            dm = re.match(r"dup\d*\((\d+)(?:<[^>]*>)?(?:,\s*(\d+)(?:<[^>]*>)?)?", line)
            if dm and any(x in active for x in dm.groups() if x is not None):
                raise AssertionError("dup alias on tracked descriptor: " + line[:160])
            continue
        if line.startswith(("close_range(", "unshare(")):
            raise AssertionError("unsupported fd-table operation: " + line[:160])
        fc = FIRST.match(line)
        launch = line.startswith(("execve(", "execveat("))
        marker = line.startswith("write(1") and "CS_MARK:" in line
        if not (launch or marker or directory in line or (fc and fc[2] in active)):
            continue
        m = CALL.fullmatch(line)
        need(m is not None, "incomplete target syscall: " + line[:160])
        name, args, result = m.groups()
        if launch:
            pat = (r'"[^"]*/run_sqlite_pack_publication\.py", "--worker", "' +
                   re.escape(db) + r'", "' + re.escape(mode) + r'",')
            need(not events and name == "execve" and result == "0" and re.search(pat, args),
                 "worker exec binding")
            events.append(["launch", mode])
            continue
        if marker:
            mm = MARK.fullmatch(args)
            need(name == "write" and mm is not None, "marker")
            phase, count = mm.groups()
            need(int(count) == len("CS_MARK:" + phase + "\n") and result == count, "marker write")
            events.append(["mark", phase])
            continue
        if name in META:
            if result.startswith("-1 ") and not result.startswith(("-1 ENOENT ", "-1 EINVAL ")):
                events.append(["error", "metadata", name, result_code(result)])
            continue
        if name in ("open", "openat"):
            pa = re.fullmatch((CWD + r", " if name == "openat" else "") + r'"([^"]+)", (.+)', args)
            if pa is None or pa[1] not in objects:
                # Ignore opens of objects/gA.meta.json or source.pack outside the tracked set.
                if directory + "/objects" in line or directory + "/resource.db" not in line:
                    continue
                raise AssertionError("target open arguments: " + line[:160])
            path, flags = pa.groups()
            kind = objects[path]
            if result.startswith("-1 "):
                events.append(["error", kind, name, result_code(result)])
                continue
            fd = FD.fullmatch(result)
            need(fd is not None and fd[2] == path and fd[1] not in active, "target open identity")
            if kind == "directory":
                need("O_RDONLY" in flags and not any(x in flags for x in ("O_RDWR", "O_WRONLY", "O_CREAT", "O_TRUNC")),
                     "directory open flags")
            elif kind == "db":
                need("O_CREAT" not in flags and "O_TRUNC" not in flags, "database open flags")
            else:
                need("O_TRUNC" not in flags, "journal open flags")
            active[fd[1]] = path
            events.append(["open", kind, int(fd[1]), flags])
            continue
        if name in ("unlink", "unlinkat"):
            if journal not in line:
                continue
            direct = name == "unlink" and args == '"' + journal + '"'
            at = name == "unlinkat" and re.fullmatch(CWD + r', "' + re.escape(journal) + r'", 0', args)
            need(direct or at, "unexpected unlink")
            events.append(["unlink", "journal", result_code(result)])
            continue
        fdm = FD.match(args)
        if fdm is None:
            if directory + "/objects" in line or directory + "/gA.meta.json" in line:
                continue
            raise AssertionError("unbound target descriptor: " + line[:160])
        fd, path = fdm.groups()
        if path not in objects:
            continue
        need(active.get(fd) == path, "descriptor lifetime/path")
        kind = objects[path]
        tail = args[fdm.end():]
        if name == "flock":
            need(kind == "directory", "flock on non-directory")
            opm = re.fullmatch(r", ([A-Z_|]+)", tail)
            need(opm is not None, "flock args")
            code = result_code(result)
            need(code == 0 or code in ("EAGAIN", "EWOULDBLOCK"), "flock result")
            events.append(["flock", int(fd), opm[1], "EAGAIN" if code == "EWOULDBLOCK" else code])
            continue
        if name == "fcntl":
            lm = re.match(r", (F_[A-Z0-9_]+)(?:,|$)", tail)
            need(lm is not None and lm[1] in LOCKS, "unsupported fcntl")
            hf = re.fullmatch(r"0x([0-9a-f]+) \(flags [^)]*\)", result)
            code = int(hf[1], 16) if hf else result_code(result)
            events.append(["read-or-lock", kind, int(fd), name, code])
            continue
        code = result_code(result)
        if name == "close":
            need(not tail and code == 0, "unchecked close")
            del active[fd]
            events.append(["close", kind, int(fd)])
        elif name in ("fsync", "fdatasync"):
            need(not tail and (code == 0 or isinstance(code, str)), "sync result")
            events.append(["sync", kind, int(fd), name, code])
        elif name == "pwrite64":
            sm = re.search(r", (\d+), (\d+)$", tail)
            need(kind in ("db", "journal") and sm is not None, "pwrite args")
            cnt, off = map(int, sm.groups())
            need(cnt > 0 and (isinstance(code, str) or 0 <= code <= cnt), "pwrite result")
            events.append(["write", kind, int(fd), cnt, off, code])
        elif name == "ftruncate":
            need(kind in ("db", "journal") and re.fullmatch(r", \d+", tail), "ftruncate args")
            events.append(["truncate", kind, int(fd), int(tail[2:]), code])
        elif name in READ:
            events.append(["read-or-lock", kind, int(fd), name, code])
        else:
            raise AssertionError("unexpected target syscall: " + line[:160])
    need(events and events[0] == ["launch", mode] and not active, "missing launch or unclosed fd")
    return events


def _marks(events):
    return [e[1] for e in events if e[0] == "mark"]


def _mutations(events):
    return [e for e in events if e[0] in ("write", "sync", "truncate", "unlink")]


def _require_lease_fd(events, expected_op):
    flocks = [(i, e) for i, e in enumerate(events) if e[0] == "flock"]
    need(len(flocks) == 1 and flocks[0][1][2] == expected_op and flocks[0][1][3] == 0,
         "expected single successful flock")
    fi, fe = flocks[0]
    lfd = fe[1]
    opens = [(i, e) for i, e in enumerate(events[:fi]) if e[:3] == ["open", "directory", lfd]]
    need(len(opens) == 1 and "O_DIRECTORY" in opens[0][1][3] and "O_NOFOLLOW" in opens[0][1][3],
         "lease fd must be opened O_DIRECTORY|O_NOFOLLOW")
    closes = [i for i, e in enumerate(events) if e == ["close", "directory", lfd] and i > fi]
    need(len(closes) == 1, "expected single lease close")
    return lfd, opens[0][0], fi, closes[0]


def qualify_pub_trace(events, mode):
    need(mode in WORKER_MODES and events and events[0] == ["launch", mode], "mode/launch")
    m = _marks(events)
    if mode == "publish-verified":
        need(m == [
            "lease-open", "lease-acquired", "pack-verified",
            "prepare-entry", "before-begin", "locked", "before-commit", "after-commit", "prepare-returned",
            "publish-entry", "before-begin", "locked", "after-ref", "after-record",
            "before-commit", "after-commit", "publish-returned", "lease-released",
        ], "publish-verified marks")
        lfd, oi, fi, lc = _require_lease_fd(events, "LOCK_EX|LOCK_NB")
        acq = events.index(["mark", "lease-acquired"])
        pv = events.index(["mark", "pack-verified"])
        pe = events.index(["mark", "prepare-entry"])
        pr = events.index(["mark", "publish-returned"])
        rel = events.index(["mark", "lease-released"])
        need(oi < fi < acq < pv < pe < pr < lc < rel, "publish lease order")
        db_opens = [i for i, e in enumerate(events) if e[:2] == ["open", "db"]]
        db_closes = [i for i, e in enumerate(events) if e[:2] == ["close", "db"]]
        need(len(db_opens) == 2 and len(db_closes) == 2 and
             all(pv < i < lc for i in db_opens + db_closes), "db lifetimes outside verified lease")
        need(not any(failed(e) for e in events if e[0] != "flock"), "unexpected error")
        need(any(e[:2] == ["write", "db"] for e in events) and
             any(e[:2] == ["sync", "db"] for e in events) and
             any(e == ["unlink", "journal", 0] for e in events), "missing commit I/O")
        return dict(lease_fd=lfd, db_writes=sum(e[:2] == ["write", "db"] for e in events),
                    db_opens=2, pack_verified=True)
    if mode == "pinned-read":
        need(m == ["lease-open", "lease-acquired", "read-entry", "pack-verified",
                   "read-returned", "lease-released"], "pinned-read marks")
        lfd, oi, fi, lc = _require_lease_fd(events, "LOCK_SH|LOCK_NB")
        acq = events.index(["mark", "lease-acquired"])
        ret = events.index(["mark", "read-returned"])
        rel = events.index(["mark", "lease-released"])
        need(oi < fi < acq < ret < lc < rel, "pinned-read lease order")
        db_opens = [(i, e) for i, e in enumerate(events) if e[:2] == ["open", "db"]]
        db_closes = [i for i, e in enumerate(events) if e[:2] == ["close", "db"]]
        need(len(db_opens) == 1 and "O_RDONLY" in db_opens[0][1][3] and "O_RDWR" not in db_opens[0][1][3] and
             len(db_closes) == 1 and acq < db_opens[0][0] < db_closes[0] < lc, "pinned-read RO db lifetime")
        need(not _mutations(events) and not any(e[:2] == ["open", "journal"] for e in events) and
             not any(failed(e) for e in events if e[0] != "flock"), "pinned-read mutated target")
        return dict(lease_fd=lfd, db_writes=0, db_opens=1, pack_verified=True)
    if mode in ("reject-missing-pack", "reject-corrupt-pack", "reject-digest-mismatch"):
        need(m == ["lease-open", "lease-acquired", "rejected", "lease-released"], f"{mode} marks")
        lfd, oi, fi, lc = _require_lease_fd(events, "LOCK_EX|LOCK_NB")
        acq = events.index(["mark", "lease-acquired"])
        rej = events.index(["mark", "rejected"])
        rel = events.index(["mark", "lease-released"])
        need(oi < fi < acq < rej < lc < rel, f"{mode} lease order")
        need(not any(e[:2] in (["open", "db"], ["open", "journal"]) for e in events) and
             not _mutations(events), f"{mode} touched database")
        return dict(lease_fd=lfd, db_writes=0, db_opens=0, pack_verified=False)
    need(m == ["lease-open", "lease-acquired", "pack-verified", "publish-entry",
               "before-begin", "locked", "publish-returned", "lease-released"],
         "stale-owner marks")
    lfd, oi, fi, lc = _require_lease_fd(events, "LOCK_EX|LOCK_NB")
    acq = events.index(["mark", "lease-acquired"])
    pv = events.index(["mark", "pack-verified"])
    ret = events.index(["mark", "publish-returned"])
    rel = events.index(["mark", "lease-released"])
    need(oi < fi < acq < pv < ret < lc < rel, "stale-owner lease order")
    db_opens = [i for i, e in enumerate(events) if e[:2] == ["open", "db"]]
    db_closes = [i for i, e in enumerate(events) if e[:2] == ["close", "db"]]
    need(len(db_opens) == 1 and len(db_closes) == 1 and pv < db_opens[0] < db_closes[0] < lc,
         "stale-owner db lifetime")
    need(not _mutations(events) and not any(e[:2] == ["open", "journal"] for e in events) and
         not any(failed(e) for e in events if e[0] != "flock"), "stale-owner mutated DB")
    return dict(lease_fd=lfd, db_writes=0, db_opens=1, pack_verified=True)
