"""Independent bounded SQLite immutable-Pack publication process-cuts oracle; no backend imports."""
import re

from protected_ref_plan import NONCLAIMS as BASE_NONCLAIMS
from sqlite_db_sync_eio_oracle import (
    BLOCK, SIZE, CONFIG, canonical, need, result_code, failed,
)
from sqlite_native_lease_oracle import verify_fdinfo, verify_contender
from sqlite_pack_publication_oracle import (
    SUITES, PACK_NAME, PACK_BYTES,
    ACTIVATE_A, ACTIVATE_B, PREPARE_GA, PUBLISH_OPA, RECONCILE_EXACT, RECONCILE_CHANGED,
    CONFIG_RO, expected_pub_states, verify_meta, verify_inspection, verify_build_complete,
)

QUALIFICATION = "SQLITE_PACK_PUBLICATION_CUTS_ONLY"
SCENARIOS = (
    "cut-before-prepare-commit",
    "cut-before-publish-commit",
    "cut-after-publish-before-ack",
    "takeover-fences-killed-owner-retry",
)
CUT_MODES = SCENARIOS
WORKER_MODES = SCENARIOS + ("pinned-read", "stale-retry")
PARK_MARKS = {
    "cut-before-prepare-commit": [
        "lease-open", "lease-acquired", "pack-verified",
        "prepare-entry", "before-begin", "locked", "before-commit",
    ],
    "cut-before-publish-commit": [
        "lease-open", "lease-acquired", "pack-verified",
        "publish-entry", "before-begin", "locked", "after-ref", "after-record", "before-commit",
    ],
    "cut-after-publish-before-ack": [
        "lease-open", "lease-acquired", "pack-verified",
        "publish-entry", "before-begin", "locked", "after-ref", "after-record",
        "before-commit", "after-commit",
    ],
    "takeover-fences-killed-owner-retry": [
        "lease-open", "lease-acquired", "pack-verified",
        "publish-entry", "before-begin", "locked", "after-ref", "after-record", "before-commit",
    ],
}
NONCLAIMS = dict(
    BASE_NONCLAIMS,
    immutable_pack_publication_cuts_only=True,
    advisory_flock_only=True,
    authenticated_principal=False,
    global_index_qualified=False,
    gc_retirement_qualified=False,
    dirty_filesystem_recovery_qualified=False,
    filesystem_replay_qualified=False,
    post_fault_recovery_qualified=False,
    device_persistence_qualified=False,
)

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


def parse_cuts_trace(raw, directory, mode, *, partial=False, killed=False):
    need(mode in WORKER_MODES and re.fullmatch(r"/[A-Za-z0-9_./-]+", directory) is not None
         and not directory.endswith("/"), "trace identity")
    need(len(raw) <= 4 * 1024 * 1024, "trace cap")
    db = directory + "/resource.db"
    journal = db + "-journal"
    objects = {directory: "directory", db: "db", journal: "journal"}
    events = []
    active = {}
    for line in raw.splitlines():
        if killed and line == "+++ killed by SIGKILL +++":
            events.append(["killed", "SIGKILL"])
            continue
        if (killed or partial) and "<unfinished ...>" in line and line.startswith("read(0<"):
            continue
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
            pat = (r'"[^"]*/run_sqlite_pack_publication_cuts\.py", "--worker", "' +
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
    need(events and events[0] == ["launch", mode], "missing launch")
    if not partial and not killed:
        need(not active, "unclosed target fd")
    return events


def _marks(events):
    return [e[1] for e in events if e[0] == "mark"]


def _mutations(events):
    return [e for e in events if e[0] in ("write", "sync", "truncate", "unlink")]


def _require_lease_fd(events, expected_op, *, closed):
    flocks = [(i, e) for i, e in enumerate(events) if e[0] == "flock"]
    need(len(flocks) == 1 and flocks[0][1][2] == expected_op and flocks[0][1][3] == 0,
         "expected single successful flock")
    fi, fe = flocks[0]
    lfd = fe[1]
    opens = [(i, e) for i, e in enumerate(events[:fi]) if e[:3] == ["open", "directory", lfd]]
    need(len(opens) == 1 and "O_DIRECTORY" in opens[0][1][3] and "O_NOFOLLOW" in opens[0][1][3],
         "lease fd must be opened O_DIRECTORY|O_NOFOLLOW")
    closes = [i for i, e in enumerate(events) if e == ["close", "directory", lfd] and i > fi]
    if closed:
        need(len(closes) == 1, "expected single lease close")
        return lfd, opens[0][0], fi, closes[0]
    need(not closes, "lease fd closed before SIGKILL")
    return lfd, opens[0][0], fi, None


def qualify_cuts_trace(events, mode, *, parked=None):
    need(mode in WORKER_MODES and events and events[0] == ["launch", mode], "mode/launch")
    m = _marks(events)
    if mode in CUT_MODES:
        exp_marks = PARK_MARKS[mode]
        need(m == exp_marks, f"{mode} marks mismatch: {m}")
        need(events[-1] == ["killed", "SIGKILL"], f"{mode} missing SIGKILL terminator")
        if parked is not None:
            need(events[:len(parked)] == parked, f"{mode} parked prefix drift")
        lfd, oi, fi, _ = _require_lease_fd(events, "LOCK_EX|LOCK_NB", closed=False)
        acq = events.index(["mark", "lease-acquired"])
        pv = events.index(["mark", "pack-verified"])
        need(oi < fi < acq < pv, f"{mode} lease/verify order")
        db_opens = [i for i, e in enumerate(events) if e[:2] == ["open", "db"]]
        need(len(db_opens) == 1 and pv < db_opens[0], f"{mode} db open count/order")
        need(not any(failed(e) for e in events if e[0] != "flock"), f"{mode} unexpected error")
        if mode == "cut-after-publish-before-ack":
            need(any(e[:2] == ["write", "db"] for e in events) and
                 any(e[:2] == ["sync", "db"] for e in events) and
                 any(e == ["unlink", "journal", 0] for e in events),
                 "cut-after-publish-before-ack missing commit I/O")
            need(not any(e[:2] == ["close", "db"] for e in events),
                 "db unexpectedly closed before after-commit park")
        else:
            need(not any(e[0] == "unlink" for e in events),
                 f"{mode} unexpectedly unlinked journal before commit")
            need(not any(e[:2] == ["close", "db"] for e in events),
                 f"{mode} unexpectedly closed db before commit")
        return dict(
            lease_fd=lfd, killed=True, lease_held_at_kill=True,
            db_opens=1,
            db_writes=sum(e[:2] == ["write", "db"] for e in events),
            journal_unlinks=sum(e == ["unlink", "journal", 0] for e in events),
            pack_verified=True,
        )
    if mode == "pinned-read":
        need(m == ["lease-open", "lease-acquired", "read-entry", "pack-verified",
                   "read-returned", "lease-released"], "pinned-read marks")
        lfd, oi, fi, lc = _require_lease_fd(events, "LOCK_SH|LOCK_NB", closed=True)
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
        return dict(lease_fd=lfd, killed=False, db_writes=0, db_opens=1, pack_verified=True)
    need(m == ["lease-open", "lease-acquired", "pack-verified", "publish-entry",
               "before-begin", "locked", "publish-returned", "lease-released"],
         "stale-retry marks")
    lfd, oi, fi, lc = _require_lease_fd(events, "LOCK_EX|LOCK_NB", closed=True)
    acq = events.index(["mark", "lease-acquired"])
    pv = events.index(["mark", "pack-verified"])
    ret = events.index(["mark", "publish-returned"])
    rel = events.index(["mark", "lease-released"])
    need(oi < fi < acq < pv < ret < lc < rel, "stale-retry lease order")
    db_opens = [i for i, e in enumerate(events) if e[:2] == ["open", "db"]]
    db_closes = [i for i, e in enumerate(events) if e[:2] == ["close", "db"]]
    need(len(db_opens) == 1 and len(db_closes) == 1 and pv < db_opens[0] < db_closes[0] < lc,
         "stale-retry db lifetime")
    need(not _mutations(events) and not any(e[:2] == ["open", "journal"] for e in events) and
         not any(failed(e) for e in events if e[0] != "flock"), "stale-retry mutated DB")
    return dict(lease_fd=lfd, killed=False, db_writes=0, db_opens=1, pack_verified=True)
