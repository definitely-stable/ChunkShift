"""Independent bounded SQLite immutable-Pack generation rotation oracle; no backend imports."""
import re

from protected_ref_plan import req, command, NONCLAIMS as BASE_NONCLAIMS
from resource_fencing_oracle import initial, expected, invariant
from sqlite_db_sync_eio_oracle import (
    BLOCK, SIZE, CONFIG, canonical, need, result_code, failed,
)
from sqlite_native_lease_oracle import verify_contender
from sqlite_pack_publication_oracle import (
    SUITES, PACK_NAME, PACK_BYTES,
    ACTIVATE_A, ACTIVATE_B, PREPARE_GA, PUBLISH_OPA,
    CONFIG_RO, verify_inspection, verify_build_complete,
)

QUALIFICATION = "SQLITE_PACK_GENERATION_ROTATION_ONLY"
SCENARIOS = (
    "pinned-reader-blocks-rotation",
    "cross-epoch-rotation-after-takeover",
    "conflict-and-reuse-guards",
    "cut-during-gB-rotation-preserves-gA",
)
WORKER_MODES = (
    "pinned-read-park",
    "blocked-writer",
    "rotate-gB",
    "pinned-read-gB",
    "stale-A-rotate",
    "owner-B-rotate",
    "guard-conflict",
    "guard-reuse",
    "guard-reconcile-required",
    "cut-before-gB-commit",
    "pinned-read-gA",
)
NONCLAIMS = dict(
    BASE_NONCLAIMS,
    immutable_pack_generation_rotation_only=True,
    advisory_flock_only=True,
    authenticated_principal=False,
    global_index_qualified=False,
    gc_retirement_qualified=False,
    dirty_filesystem_recovery_qualified=False,
    filesystem_replay_qualified=False,
    post_fault_recovery_qualified=False,
    device_persistence_qualified=False,
)

PREPARE_GB = command("prepare", "gB")
PUBLISH_OPB_A = command("normal", req(owner="A", epoch=1, op="opB", ref="gA", revision=1, candidate="gB"))
PUBLISH_OPB_B = command("normal", req(owner="B", epoch=2, op="opB", ref="gA", revision=1, candidate="gB"))
GUARD_CONFLICT = command("normal", req(owner="A", epoch=1, op="opB", ref="g0", revision=0, candidate="gB"))
GUARD_REUSE = command("normal", req(owner="A", epoch=1, op="opB", ref="gA", revision=1, candidate="gA"))
GUARD_RECONCILE = command("normal", req(owner="A", epoch=1, op="opA", ref="gA", revision=1, candidate="gB"))

RECONCILE_OPA_A_EXACT = command("reconcile", req(owner="A", epoch=1, op="opA", ref="g0", revision=0, candidate="gA"))
RECONCILE_OPA_A_CHANGED = command("reconcile", req(owner="B", epoch=1, op="opA", ref="g0", revision=0, candidate="gA"))
RECONCILE_OPB_A_EXACT = command("reconcile", req(owner="A", epoch=1, op="opB", ref="gA", revision=1, candidate="gB"))
RECONCILE_OPB_A_CHANGED = command("reconcile", req(owner="B", epoch=1, op="opB", ref="gA", revision=1, candidate="gB"))
RECONCILE_OPB_B_EXACT = command("reconcile", req(owner="B", epoch=2, op="opB", ref="gA", revision=1, candidate="gB"))
RECONCILE_OPB_B_CHANGED = command("reconcile", req(owner="A", epoch=2, op="opB", ref="gA", revision=1, candidate="gB"))

PACK_REL = {
    "gA": "gA/" + PACK_NAME,
    "gB": "gB/" + PACK_NAME,
}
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

MARKS = {
    "pinned-read-park": [
        "lease-open", "lease-acquired", "read-entry", "pack-verified",
        "pinned-park", "released", "read-returned", "lease-released",
    ],
    "pinned-read-park-prefix": [
        "lease-open", "lease-acquired", "read-entry", "pack-verified", "pinned-park",
    ],
    "blocked-writer": ["lease-open", "lease-busy", "lease-released"],
    "rotate-gB": [
        "lease-open", "lease-acquired", "pack-verified",
        "prepare-entry", "before-begin", "locked", "before-commit", "after-commit", "prepare-returned",
        "publish-entry", "before-begin", "locked", "after-ref", "after-record",
        "before-commit", "after-commit", "publish-returned", "lease-released",
    ],
    "owner-B-rotate": [
        "lease-open", "lease-acquired", "pack-verified",
        "prepare-entry", "before-begin", "locked", "before-commit", "after-commit", "prepare-returned",
        "publish-entry", "before-begin", "locked", "after-ref", "after-record",
        "before-commit", "after-commit", "publish-returned", "lease-released",
    ],
    "pinned-read-gB": [
        "lease-open", "lease-acquired", "read-entry", "pack-verified", "read-returned", "lease-released",
    ],
    "pinned-read-gA": [
        "lease-open", "lease-acquired", "read-entry", "pack-verified", "read-returned", "lease-released",
    ],
    "stale-A-rotate": [
        "lease-open", "lease-acquired", "pack-verified",
        "publish-entry", "before-begin", "locked", "publish-returned", "lease-released",
    ],
    "guard-conflict": [
        "lease-open", "lease-acquired", "pack-verified",
        "publish-entry", "before-begin", "locked", "publish-returned", "lease-released",
    ],
    "guard-reuse": [
        "lease-open", "lease-acquired", "pack-verified",
        "publish-entry", "before-begin", "locked", "publish-returned", "lease-released",
    ],
    "guard-reconcile-required": [
        "lease-open", "lease-acquired", "pack-verified",
        "publish-entry", "before-begin", "locked", "publish-returned", "lease-released",
    ],
    "cut-before-gB-commit": [
        "lease-open", "lease-acquired", "pack-verified",
        "publish-entry", "before-begin", "locked", "after-ref", "after-record", "before-commit",
    ],
}


def expected_rot_states():
    s0 = initial()
    s1, st = expected(s0, ACTIVATE_A["mode"], ACTIVATE_A["arg"])
    need(st == "ACTIVATED", "act A")
    s2, st = expected(s1, PREPARE_GA["mode"], PREPARE_GA["arg"])
    need(st == "PREPARED", "prep gA")
    after_gA, st = expected(s2, PUBLISH_OPA["mode"], PUBLISH_OPA["arg"])
    need(st == "MODEL_COMMITTED", "pub gA")

    s_prep_b, st = expected(after_gA, PREPARE_GB["mode"], PREPARE_GB["arg"])
    need(st == "PREPARED", "prep gB")
    after_gB_A, st = expected(s_prep_b, PUBLISH_OPB_A["mode"], PUBLISH_OPB_A["arg"])
    need(st == "MODEL_COMMITTED", "pub gB A")

    after_takeover_B, st = expected(after_gA, ACTIVATE_B["mode"], ACTIVATE_B["arg"])
    need(st == "ACTIVATED", "act B")
    s_prep_b_B, st = expected(after_takeover_B, PREPARE_GB["mode"], PREPARE_GB["arg"])
    need(st == "PREPARED", "prep gB B")
    after_gB_B, st = expected(s_prep_b_B, PUBLISH_OPB_B["mode"], PUBLISH_OPB_B["arg"])
    need(st == "MODEL_COMMITTED", "pub gB B")

    for s in (after_gA, s_prep_b, after_gB_A, after_takeover_B, s_prep_b_B, after_gB_B):
        invariant(s)
    return dict(
        after_gA=after_gA,
        after_gA_prep_gB=s_prep_b,
        after_gB_A=after_gB_A,
        after_takeover_B=after_takeover_B,
        after_gB_B=after_gB_B,
    )


def verify_gen_meta(meta, candidate, suite, expected_digest=None, expected_pack_id=None):
    need(candidate in ("gA", "gB"), "candidate")
    need(type(meta) is dict and set(meta) == {
        "candidate", "suite", "pack_file", "pack_id", "pack_digest", "bytes", "frames",
    }, "meta fields")
    need(meta["candidate"] == candidate and meta["suite"] == suite and suite in SUITES and
         meta["pack_file"] == PACK_REL[candidate] and meta["bytes"] == PACK_BYTES and
         type(meta["pack_id"]) is str and HEX64.fullmatch(meta["pack_id"]) is not None and
         type(meta["pack_digest"]) is str and HEX64.fullmatch(meta["pack_digest"]) is not None and
         type(meta["frames"]) is list and len(meta["frames"]) == 2,
         "meta values")
    if expected_digest is not None:
        need(meta["pack_digest"] == expected_digest, "meta digest mismatch")
    if expected_pack_id is not None:
        need(meta["pack_id"] == expected_pack_id, "meta pack_id mismatch")


def verify_shared_fdinfo(text):
    locks = [l for l in text.splitlines() if l.startswith("lock:")]
    need(len(locks) == 1 and "FLOCK" in locks[0] and "ADVISORY" in locks[0] and "READ" in locks[0],
         f"expected single FLOCK ADVISORY READ: {text!r}")


def verify_exclusive_fdinfo(text):
    locks = [l for l in text.splitlines() if l.startswith("lock:")]
    need(len(locks) == 1 and "FLOCK" in locks[0] and "ADVISORY" in locks[0] and "WRITE" in locks[0],
         f"expected single FLOCK ADVISORY WRITE: {text!r}")


def parse_rot_trace(raw, directory, mode, *, partial=False, killed=False):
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
            pat = (r'"[^"]*/run_sqlite_pack_generation_rotation\.py", "--worker", "' +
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
            if directory + "/objects" in line:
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


def _require_lease_fd(events, expected_op, *, expected_code=0, closed=True):
    flocks = [(i, e) for i, e in enumerate(events) if e[0] == "flock"]
    need(len(flocks) == 1 and flocks[0][1][2] == expected_op and flocks[0][1][3] == expected_code,
         f"expected single flock {expected_op}={expected_code}")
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


def qualify_rot_trace(events, mode, *, parked=None):
    need(mode in WORKER_MODES and events and events[0] == ["launch", mode], "mode/launch")
    m = _marks(events)
    if mode == "blocked-writer":
        need(m == MARKS[mode], f"blocked-writer marks: {m}")
        lfd, oi, fi, lc = _require_lease_fd(events, "LOCK_EX|LOCK_NB", expected_code="EAGAIN", closed=True)
        busy = events.index(["mark", "lease-busy"])
        rel = events.index(["mark", "lease-released"])
        need(oi < fi < busy < lc < rel, "blocked-writer lease order")
        need(not any(e[:2] in (["open", "db"], ["open", "journal"]) for e in events) and
             not _mutations(events), "blocked-writer touched DB")
        return dict(lease_fd=lfd, killed=False, db_opens=0, db_writes=0, pack_verified=False,
                    flock_result="EAGAIN")
    if mode == "cut-before-gB-commit":
        need(m == MARKS[mode] and events[-1] == ["killed", "SIGKILL"], f"cut marks/kill: {m}")
        if parked is not None:
            need(events[:len(parked)] == parked, "cut parked prefix drift")
        lfd, oi, fi, _ = _require_lease_fd(events, "LOCK_EX|LOCK_NB", closed=False)
        acq = events.index(["mark", "lease-acquired"])
        pv = events.index(["mark", "pack-verified"])
        db_opens = [i for i, e in enumerate(events) if e[:2] == ["open", "db"]]
        need(oi < fi < acq < pv < db_opens[0] and len(db_opens) == 1, "cut db open order")
        need(not any(e[0] == "unlink" for e in events) and
             not any(e[:2] == ["close", "db"] for e in events) and
             not any(failed(e) for e in events if e[0] != "flock"), "cut unexpected state")
        return dict(lease_fd=lfd, killed=True, lease_held_at_kill=True, db_opens=1,
                    db_writes=sum(e[:2] == ["write", "db"] for e in events),
                    journal_unlinks=0, pack_verified=True)
    if mode in ("pinned-read-park", "pinned-read-gB", "pinned-read-gA"):
        need(m == MARKS[mode], f"{mode} marks: {m}")
        if parked is not None:
            need(events[:len(parked)] == parked, f"{mode} parked prefix drift")
        lfd, oi, fi, lc = _require_lease_fd(events, "LOCK_SH|LOCK_NB", closed=True)
        acq = events.index(["mark", "lease-acquired"])
        ret = events.index(["mark", "read-returned"])
        rel = events.index(["mark", "lease-released"])
        db_opens = [(i, e) for i, e in enumerate(events) if e[:2] == ["open", "db"]]
        db_closes = [i for i, e in enumerate(events) if e[:2] == ["close", "db"]]
        need(len(db_opens) == 1 and "O_RDONLY" in db_opens[0][1][3] and "O_RDWR" not in db_opens[0][1][3] and
             len(db_closes) == 1 and oi < fi < acq < db_opens[0][0] < db_closes[0] < ret < lc < rel,
             f"{mode} RO db lifetime")
        need(not _mutations(events) and
             not any(failed(e) for e in events if e[0] != "flock"), f"{mode} mutated target")
        journal_opens = [e for e in events if e[:2] == ["open", "journal"]]
        if mode == "pinned-read-gA":
            need(all("O_RDONLY" in e[3] and not any(x in e[3] for x in ("O_RDWR", "O_WRONLY", "O_CREAT", "O_TRUNC"))
                     for e in journal_opens), f"{mode} non-readonly journal open")
        else:
            need(not journal_opens, f"{mode} unexpectedly opened journal")
        return dict(lease_fd=lfd, killed=False, db_opens=1, db_writes=0, pack_verified=True)
    if mode in ("rotate-gB", "owner-B-rotate"):
        need(m == MARKS[mode], f"{mode} marks: {m}")
        lfd, oi, fi, lc = _require_lease_fd(events, "LOCK_EX|LOCK_NB", closed=True)
        acq = events.index(["mark", "lease-acquired"])
        pv = events.index(["mark", "pack-verified"])
        pr = events.index(["mark", "publish-returned"])
        rel = events.index(["mark", "lease-released"])
        db_opens = [i for i, e in enumerate(events) if e[:2] == ["open", "db"]]
        db_closes = [i for i, e in enumerate(events) if e[:2] == ["close", "db"]]
        need(len(db_opens) == 2 and len(db_closes) == 2 and
             oi < fi < acq < pv < db_opens[0] and all(pv < i < lc for i in db_opens + db_closes) and
             pr < lc < rel, f"{mode} lease/db order")
        need(not any(failed(e) for e in events if e[0] != "flock"), f"{mode} unexpected error")
        need(any(e[:2] == ["write", "db"] for e in events) and
             any(e[:2] == ["sync", "db"] for e in events) and
             any(e == ["unlink", "journal", 0] for e in events), f"{mode} missing commit I/O")
        return dict(lease_fd=lfd, killed=False, db_opens=2,
                    db_writes=sum(e[:2] == ["write", "db"] for e in events), pack_verified=True)
    # stale-A-rotate and guard-*
    need(m == MARKS[mode], f"{mode} marks: {m}")
    lfd, oi, fi, lc = _require_lease_fd(events, "LOCK_EX|LOCK_NB", closed=True)
    acq = events.index(["mark", "lease-acquired"])
    pv = events.index(["mark", "pack-verified"])
    ret = events.index(["mark", "publish-returned"])
    rel = events.index(["mark", "lease-released"])
    db_opens = [i for i, e in enumerate(events) if e[:2] == ["open", "db"]]
    db_closes = [i for i, e in enumerate(events) if e[:2] == ["close", "db"]]
    need(len(db_opens) == 1 and len(db_closes) == 1 and
         oi < fi < acq < pv < db_opens[0] < db_closes[0] < ret < lc < rel, f"{mode} lease/db order")
    need(not _mutations(events) and not any(e[:2] == ["open", "journal"] for e in events) and
         not any(failed(e) for e in events if e[0] != "flock"), f"{mode} mutated DB")
    return dict(lease_fd=lfd, killed=False, db_opens=1, db_writes=0, pack_verified=True)
