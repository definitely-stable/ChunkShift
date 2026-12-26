"""Independent bounded SQLite native directory-lease composition oracle; no backend imports."""
import re

from protected_ref_plan import req, command, NONCLAIMS as BASE_NONCLAIMS
from resource_fencing_oracle import initial, expected, invariant
from sqlite_db_sync_eio_oracle import (
    BLOCK, SIZE, CONFIG, canonical, need, result_code, failed,
)

QUALIFICATION = "SQLITE_NATIVE_LEASE_COMPOSITION_ONLY"
SCENARIOS = (
    "leased-publish",
    "lease-busy",
    "unleased-stale-fenced",
    "lease-gap-fenced",
    "leased-kill-before-commit",
)
WORKER_MODES = (
    "leased-publish",
    "reconcile-exact",
    "reconcile-changed",
    "lease-busy",
    "unleased-stale-fenced",
    "lease-gap-fenced",
    "leased-kill-before-commit",
)
NONCLAIMS = dict(
    BASE_NONCLAIMS,
    native_lease_composition_only=True,
    advisory_flock_only=True,
    authenticated_principal=False,
    immutable_publication_composition_qualified=False,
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


def expected_states():
    s0 = initial()
    s1, st = expected(s0, ACTIVATE_A["mode"], ACTIVATE_A["arg"])
    need(st == "ACTIVATED", "activate A oracle")
    after_setup, st = expected(s1, PREPARE_GA["mode"], PREPARE_GA["arg"])
    need(st == "PREPARED", "prepare gA oracle")
    after_publish, st = expected(after_setup, PUBLISH_OPA["mode"], PUBLISH_OPA["arg"])
    need(st == "MODEL_COMMITTED", "publish opA oracle")
    after_activate_b, st = expected(s1, ACTIVATE_B["mode"], ACTIVATE_B["arg"])
    need(st == "ACTIVATED", "activate B oracle")
    after_gap_setup, st = expected(after_setup, ACTIVATE_B["mode"], ACTIVATE_B["arg"])
    need(st == "ACTIVATED", "gap activate B oracle")
    for s in (after_setup, after_publish, after_activate_b, after_gap_setup):
        invariant(s)
    return dict(
        after_setup=after_setup,
        after_publish=after_publish,
        after_activate_b=after_activate_b,
        after_gap_setup=after_gap_setup,
    )


def verify_fdinfo(text):
    locks = [line for line in text.splitlines() if line.startswith("lock:")]
    need(len(locks) == 1 and re.search(r"\bFLOCK\s+ADVISORY\s+WRITE\b", locks[0]) is not None,
         "expected single FLOCK ADVISORY WRITE lock in fdinfo")


def verify_contender(row, mode, acquired):
    need(mode in ("ex", "sh") and type(acquired) is bool, "contender expectation")
    need(type(row) is dict and set(row) == {"mode", "acquired", "errno", "opened_db", "directory", "pid"},
         "contender fields")
    need(row["mode"] == mode and row["acquired"] is acquired and
         row["errno"] == (0 if acquired else 11) and row["opened_db"] is False and
         type(row["pid"]) is int and row["pid"] > 0 and
         re.fullmatch(r"/[A-Za-z0-9_./-]+", row["directory"]) is not None,
         "contender verdict")


def parse_lease_trace(raw, directory, mode, *, partial=False, killed=False):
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
        if killed and "<unfinished ...>" in line and line.startswith("read(0<"):
            continue
        fc = FIRST.match(line)
        launch = line.startswith(("execve(", "execveat("))
        marker = line.startswith("write(1") and "CS_MARK:" in line
        if line.startswith(("dup(", "dup2(", "dup3(")):
            dm = re.match(r"dup\d*\((\d+)(?:<[^>]*>)?(?:,\s*(\d+)(?:<[^>]*>)?)?", line)
            if dm and any(x in active for x in dm.groups() if x is not None):
                raise AssertionError("dup alias on tracked descriptor: " + line[:160])
            continue
        if line.startswith(("close_range(", "unshare(")):
            raise AssertionError("unsupported fd-table operation: " + line[:160])
        if not (launch or marker or directory in line or (fc and fc[2] in active)):
            continue
        m = CALL.fullmatch(line)
        need(m is not None, "incomplete target syscall: " + line[:160])
        name, args, result = m.groups()
        if launch:
            pat = (r'"[^"]*/run_sqlite_native_lease\.py", "--worker", "' +
                   re.escape(db) + r'", "' + re.escape(mode) + r'"\],')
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
            need(pa is not None and pa[1] in objects, "target open arguments")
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
            direct = name == "unlink" and args == '"' + journal + '"'
            at = name == "unlinkat" and re.fullmatch(CWD + r', "' + re.escape(journal) + r'", 0', args)
            need(direct or at, "unexpected unlink")
            events.append(["unlink", "journal", result_code(result)])
            continue
        fdm = FD.match(args)
        need(fdm is not None, "unbound target descriptor: " + line[:160])
        fd, path = fdm.groups()
        need(path in objects and active.get(fd) == path, "descriptor lifetime/path")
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
    if killed:
        need(events[-1] == ["killed", "SIGKILL"] and bool(active), "missing SIGKILL or no held descriptors")
    elif not partial:
        need(not active, "unclosed target descriptor")
    return events


def _marks(events):
    return [e[1] for e in events if e[0] == "mark"]


def _is_lease_dir_open(e):
    return (e[:2] == ["open", "directory"] and "O_DIRECTORY" in e[3] and "O_NOFOLLOW" in e[3])


def _mutations(events):
    return [e for e in events if e[0] in ("write", "sync", "truncate", "unlink")]


def _require_lease_fd(events, expected_op, expected_result):
    flocks = [(i, e) for i, e in enumerate(events) if e[0] == "flock"]
    need(len(flocks) == 1, "expected single flock call")
    fi, fe = flocks[0]
    need(fe[2] == expected_op and fe[3] == expected_result, "flock op/result mismatch")
    lfd = fe[1]
    opens = [(i, e) for i, e in enumerate(events[:fi]) if e[:3] == ["open", "directory", lfd]]
    need(len(opens) == 1 and _is_lease_dir_open(opens[0][1]), "lease fd must be opened O_DIRECTORY|O_NOFOLLOW")
    return lfd, opens[0][0], fi


def qualify_lease_trace(events, mode, *, parked=None):
    need(mode in WORKER_MODES and events and events[0] == ["launch", mode], "mode/launch")
    if parked is not None:
        need(events[:len(parked)] == parked, "parked trace prefix differs")
    m = _marks(events)
    if mode == "leased-publish":
        need(m == ["lease-open", "lease-acquired", "entry", "before-begin", "locked",
                   "after-ref", "after-record", "before-commit", "released",
                   "after-commit", "returned", "lease-released"], "leased-publish marks")
        lfd, oi, fi = _require_lease_fd(events, "LOCK_EX|LOCK_NB", 0)
        closes = [i for i, e in enumerate(events) if e == ["close", "directory", lfd] and i > fi]
        need(len(closes) == 1, "expected single lease close")
        lc = closes[0]
        acq = events.index(["mark", "lease-acquired"])
        ret = events.index(["mark", "returned"])
        rel = events.index(["mark", "lease-released"])
        need(oi < fi < acq < ret < lc < rel, "lease enclosure order")
        db_opens = [i for i, e in enumerate(events) if e[:2] == ["open", "db"]]
        db_closes = [i for i, e in enumerate(events) if e[:2] == ["close", "db"]]
        need(len(db_opens) == 1 and len(db_closes) == 1 and acq < db_opens[0] < db_closes[0] < lc,
             "db lifetime outside lease")
        need(not any(failed(e) for e in events if e[0] != "flock"), "unexpected error")
        need(any(e[:2] == ["write", "journal"] for e in events) and
             any(e[:2] == ["sync", "journal"] for e in events) and
             any(e[:2] == ["write", "db"] for e in events) and
             any(e[:2] == ["sync", "db"] for e in events) and
             any(e == ["unlink", "journal", 0] for e in events), "missing commit I/O")
        return dict(lease_fd=lfd, flock_op="LOCK_EX|LOCK_NB", db_writes=sum(e[:2] == ["write", "db"] for e in events),
                    continuous_lease=True, killed=False)
    if mode in ("reconcile-exact", "reconcile-changed"):
        need(m == ["lease-open", "lease-acquired", "entry", "returned", "lease-released"], "reconcile marks")
        lfd, oi, fi = _require_lease_fd(events, "LOCK_SH|LOCK_NB", 0)
        closes = [i for i, e in enumerate(events) if e == ["close", "directory", lfd] and i > fi]
        need(len(closes) == 1, "reconcile lease close")
        lc = closes[0]
        acq = events.index(["mark", "lease-acquired"])
        ret = events.index(["mark", "returned"])
        rel = events.index(["mark", "lease-released"])
        need(oi < fi < acq < ret < lc < rel, "reconcile lease order")
        db_opens = [(i, e) for i, e in enumerate(events) if e[:2] == ["open", "db"]]
        db_closes = [i for i, e in enumerate(events) if e[:2] == ["close", "db"]]
        need(len(db_opens) == 1 and "O_RDONLY" in db_opens[0][1][3] and "O_RDWR" not in db_opens[0][1][3] and
             len(db_closes) == 1 and acq < db_opens[0][0] < db_closes[0] < lc, "reconcile RO db lifetime")
        need(not _mutations(events) and not any(e[:2] == ["open", "journal"] for e in events) and
             not any(failed(e) for e in events if e[0] != "flock"), "reconcile mutated target")
        return dict(lease_fd=lfd, flock_op="LOCK_SH|LOCK_NB", db_writes=0, continuous_lease=True, killed=False)
    if mode == "lease-busy":
        need(m == ["lease-open", "lease-refused"], "lease-busy marks")
        lfd, oi, fi = _require_lease_fd(events, "LOCK_EX|LOCK_NB", "EAGAIN")
        closes = [i for i, e in enumerate(events) if e == ["close", "directory", lfd] and i > fi]
        need(len(closes) == 1 and oi < fi < closes[0], "lease-busy close")
        need(not any(e[:2] in (["open", "db"], ["open", "journal"]) for e in events) and
             not _mutations(events), "lease-busy touched database")
        return dict(lease_fd=lfd, flock_op="LOCK_EX|LOCK_NB", db_writes=0, continuous_lease=False, killed=False)
    if mode == "unleased-stale-fenced":
        need(m == ["entry", "before-begin", "locked", "returned"], "unleased-stale-fenced marks")
        need(not any(e[0] == "flock" for e in events) and
             not any(e[:2] == ["open", "directory"] for e in events) and
             not _mutations(events) and not any(e[:2] == ["open", "journal"] for e in events) and
             not any(failed(e) for e in events), "unleased stale writer used lease or mutated DB")
        return dict(lease_fd=None, flock_op=None, db_writes=0, continuous_lease=False, killed=False)
    if mode == "lease-gap-fenced":
        need(m == ["lease-open", "lease-acquired", "entry", "before-begin", "locked", "returned", "lease-released"],
             "lease-gap-fenced marks")
        lfd, oi, fi = _require_lease_fd(events, "LOCK_EX|LOCK_NB", 0)
        closes = [i for i, e in enumerate(events) if e == ["close", "directory", lfd] and i > fi]
        need(len(closes) == 1, "lease-gap close")
        lc = closes[0]
        acq = events.index(["mark", "lease-acquired"])
        ret = events.index(["mark", "returned"])
        rel = events.index(["mark", "lease-released"])
        need(oi < fi < acq < ret < lc < rel, "lease-gap order")
        db_opens = [i for i, e in enumerate(events) if e[:2] == ["open", "db"]]
        db_closes = [i for i, e in enumerate(events) if e[:2] == ["close", "db"]]
        need(len(db_opens) == 1 and len(db_closes) == 1 and acq < db_opens[0] < db_closes[0] < lc,
             "lease-gap db lifetime")
        need(not _mutations(events) and not any(e[:2] == ["open", "journal"] for e in events) and
             not any(failed(e) for e in events if e[0] != "flock"), "lease-gap mutated DB")
        return dict(lease_fd=lfd, flock_op="LOCK_EX|LOCK_NB", db_writes=0, continuous_lease=True, killed=False)
    need(m == ["lease-open", "lease-acquired", "entry", "before-begin", "locked",
               "after-ref", "after-record", "before-commit"], "kill marks")
    need(events[-1] == ["killed", "SIGKILL"], "missing SIGKILL")
    lfd, oi, fi = _require_lease_fd(events, "LOCK_EX|LOCK_NB", 0)
    need(not any(e == ["close", "directory", lfd] for e in events[fi:]), "lease closed before SIGKILL")
    need(not any(e[:2] in (["write", "db"], ["sync", "db"], ["truncate", "db"]) for e in events) and
         not any(e[0] == "unlink" for e in events), "DB dirtied or journal unlinked before SIGKILL")
    return dict(lease_fd=lfd, flock_op="LOCK_EX|LOCK_NB", db_writes=0, continuous_lease=True, killed=True)
