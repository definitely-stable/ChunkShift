"""Independent bounded SQLite immutable-Pack EIO and clone recovery oracle; no backend imports."""
from pathlib import PurePosixPath
import re
import struct

from protected_ref_plan import NONCLAIMS as BASE_NONCLAIMS
from sqlite_db_sync_eio_oracle import (
    BLOCK, SIZE, CONFIG, canonical, need, extent, tables, result_code, failed,
)
from sqlite_journal_sync_eio_oracle import mount_evidence
from sqlite_native_lease_oracle import verify_fdinfo, verify_contender
from sqlite_pack_publication_oracle import (
    SUITES, PACK_NAME, PACK_BYTES,
    ACTIVATE_A, PREPARE_GA, PUBLISH_OPA, RECONCILE_EXACT, RECONCILE_CHANGED,
    CONFIG_RO, expected_pub_states, verify_meta, verify_inspection, verify_build_complete,
)

QUALIFICATION = "SQLITE_PACK_PUBLICATION_EIO_RECOVERY_ONLY"
LANES = ("control", "fault")
WORKER_MODES = (
    "publish-control",
    "publish-fault",
    "pinned-read",
    "reconcile-exact",
    "reconcile-changed",
    "engine-recover",
)
PARK_MARKS = [
    "lease-open", "lease-acquired", "pack-verified",
    "publish-entry", "before-begin", "locked", "after-ref", "after-record", "before-commit",
]
FIEMAP_EXTENTS = 32
FIEMAP_HDR_BYTES = 32
FIEMAP_EXT_BYTES = 56
FIEMAP_BUF_BYTES = FIEMAP_HDR_BYTES + FIEMAP_EXTENTS * FIEMAP_EXT_BYTES

NONCLAIMS = dict(
    BASE_NONCLAIMS,
    immutable_pack_eio_recovery_only=True,
    advisory_flock_only=True,
    authenticated_principal=False,
    global_index_qualified=False,
    gc_retirement_qualified=False,
    dirty_filesystem_recovery_qualified=False,
    filesystem_replay_qualified=False,
    device_persistence_qualified=False,
    windows_ordering_qualified=False,
    journal_fault_qualified=False,
    directory_fault_qualified=False,
    production_recovery_qualified=False,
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


def phases(lane):
    need(lane in LANES, f"unknown lane: {lane}")
    return ("initial-ro", "engine-rw", "final-ro") if lane == "fault" else ("initial-ro",)


def expected_reconcile_reply(lane, phase, binding):
    need(lane in LANES and phase in phases(lane) and binding in ("exact", "changed"), "reconcile args")
    if lane == "fault" and phase == "initial-ro":
        return dict(status="UNKNOWN", sqlite_error="SQLITE_READONLY_ROLLBACK", error_stage="connect", config=None)
    if lane == "control":
        st = "HISTORICAL_COMMIT" if binding == "exact" else "BINDING_CONFLICT"
    else:
        st = "UNKNOWN"
    return dict(status=st, sqlite_error=None, error_stage=None, config=CONFIG_RO)


def parse_multi_fiemap(buf, expected_size):
    """Parse a multi-extent FIEMAP buffer into sorted physical [start, end) ranges."""
    need(len(buf) == FIEMAP_BUF_BYTES, f"multi-fiemap size: {len(buf)}")
    start, length, flags, mapped, count, reserved = struct.unpack_from("<QQIIII", buf, 0)
    need(start == 0 and length >= expected_size and flags == 0 and reserved == 0 and
         1 <= mapped <= count == FIEMAP_EXTENTS, f"multi-fiemap header: {(start, length, flags, mapped, count)}")
    ranges = []
    covered = 0
    for i in range(mapped):
        logical, physical, elen, r0, r1, eflags, r2, r3, r4 = struct.unpack_from(
            "<QQQQQIIII", buf, FIEMAP_HDR_BYTES + i * FIEMAP_EXT_BYTES)
        need(not (r0 or r1 or r2 or r3 or r4) and logical % BLOCK == 0 and
             physical % BLOCK == 0 and elen >= BLOCK and elen % BLOCK == 0 and
             0 < physical and physical + elen <= SIZE, f"bad extent {i}")
        ranges.append([physical, physical + elen])
        covered += elen
    need(covered >= expected_size, f"fiemap did not cover file: {covered} < {expected_size}")
    return ranges


def assert_disjoint_from_block(block_start, ranges, label):
    need(type(block_start) is int and 0 < block_start and block_start % BLOCK == 0 and
         block_start + BLOCK <= SIZE, "bad block_start")
    block_end = block_start + BLOCK
    for start, end in ranges:
        need(end <= block_start or start >= block_end,
             f"{label} extent [{start}, {end}) overlaps target [{block_start}, {block_end})")


def verify_remount_record(row, phase):
    need(set(row) == {
        "mode", "loop", "loop_identity", "backing", "mountpoint", "device", "root_device",
        "source", "fstype", "options", "effective", "block_ro", "statvfs_ro", "capacity",
    }, "mount fields")
    ro = phase != "engine-rw"
    need(row["mode"] == ("ro" if ro else "rw") and row["fstype"] == "ext4" and
         re.fullmatch(r"/dev/loop[0-9]+", row["loop"]) and row["source"] == row["loop"] and
         re.fullmatch(r"[0-9]+:[0-9]+", row["loop_identity"]) and
         type(row["device"]) is int and row["device"] > 0 and
         type(row["root_device"]) is int and row["root_device"] == row["device"] and
         type(row["block_ro"]) is int and row["block_ro"] == int(ro) and
         type(row["statvfs_ro"]) is bool and row["statvfs_ro"] == ro and
         type(row["capacity"]) is int and row["capacity"] == SIZE, "mount identity/mode")
    dev = row["device"]
    major = ((dev >> 8) & 0xfff) | ((dev >> 32) & ~0xfff)
    minor = (dev & 0xff) | ((dev >> 12) & ~0xff)
    need(major == 7 and row["loop_identity"] == f"{major}:{minor}", "loop dev_t binding")
    point = PurePosixPath(row["mountpoint"])
    backing = PurePosixPath(row["backing"])
    need(point.is_absolute() and point.name == "mount" and
         point.parent.name.startswith("chunkshift-sqlite-packeio-remount-") and
         backing == point.parent / "clone.img" and
         re.fullmatch(r"/[A-Za-z0-9_./-]+", str(point)), "private mount path")
    opts = row["options"].split(",")
    effective = row["effective"].splitlines()
    need(all(x in opts for x in ("nodev", "nosuid", "noexec", "noatime")), "mount safety")
    if ro:
        need(opts.count("ro") == 1 and "rw" not in opts + effective and
             any(x in opts + effective for x in ("noload", "norecovery")) and
             not any(x in opts + effective for x in ("discard", "errors=panic")),
             "read-only no-replay policy")
    else:
        need(not any(x in opts + effective for x in ("noload", "norecovery")),
             "unexpected RW no-replay mode")
        mount_evidence(row["options"], row["effective"])


def parse_eio_trace(raw, directory, mode, *, partial=False):
    need(mode in WORKER_MODES and re.fullmatch(r"/[A-Za-z0-9_./-]+", directory) is not None
         and not directory.endswith("/"), "trace identity")
    need(len(raw) <= 4 * 1024 * 1024, "trace cap")
    db = directory + "/resource.db"
    journal = db + "-journal"
    objects = {directory: "directory", db: "db", journal: "journal"}
    events = []
    active = {}
    for line in raw.splitlines():
        if partial and "<unfinished ...>" in line and line.startswith("read(0<"):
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
            pat = (r'"[^"]*/run_sqlite_pack_eio_recovery\.py", "--worker", "' +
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
    if not partial:
        need(not active, "unclosed target fd")
    return events


def _marks(events):
    return [e[1] for e in events if e[0] == "mark"]


def _mutations(events):
    return [e for e in events if e[0] in ("write", "sync", "truncate", "unlink")]


def _require_lease_fd(events, expected_op):
    flocks = [(i, e) for i, e in enumerate(events) if e[0] == "flock"]
    need(len(flocks) == 1 and flocks[0][1][2] == expected_op and flocks[0][1][3] == 0,
         f"expected single flock {expected_op}=0")
    fi, fe = flocks[0]
    lfd = fe[1]
    opens = [(i, e) for i, e in enumerate(events[:fi]) if e[:3] == ["open", "directory", lfd]]
    need(len(opens) == 1 and "O_DIRECTORY" in opens[0][1][3] and "O_NOFOLLOW" in opens[0][1][3],
         "lease fd must be opened O_DIRECTORY|O_NOFOLLOW")
    closes = [i for i, e in enumerate(events) if e == ["close", "directory", lfd] and i > fi]
    need(len(closes) == 1, "expected single lease close")
    return lfd, opens[0][0], fi, closes[0]


def qualify_eio_trace(events, mode, *, parked=None, hot=False):
    need(mode in WORKER_MODES and events and events[0] == ["launch", mode], "mode/launch")
    m = _marks(events)
    if mode in ("publish-control", "publish-fault"):
        fault = mode == "publish-fault"
        exp = PARK_MARKS + ["released"] + ([] if fault else ["after-commit"]) + ["publish-returned", "lease-released"]
        need(m == exp, f"{mode} marks mismatch: {m}")
        if parked is not None:
            need(events[:len(parked)] == parked, f"{mode} parked prefix drift")
        lfd, oi, fi, lc = _require_lease_fd(events, "LOCK_EX|LOCK_NB")
        acq = events.index(["mark", "lease-acquired"])
        pv = events.index(["mark", "pack-verified"])
        rel_idx = events.index(["mark", "released"])
        ret = events.index(["mark", "publish-returned"])
        lrel = events.index(["mark", "lease-released"])
        need(oi < fi < acq < pv < rel_idx < ret < lc < lrel, f"{mode} lease order")
        errors = [i for i, e in enumerate(events) if failed(e)]
        syncs = [i for i, e in enumerate(events) if e[:2] == ["sync", "db"]]
        need(syncs, f"{mode} missing DB sync")
        boundary = syncs[0]
        dbwrites = [i for i, e in enumerate(events[:boundary]) if e[:2] == ["write", "db"]]
        journals = [i for i, e in enumerate(events[:boundary]) if e[:2] == ["write", "journal"]]
        jsyncs = [i for i, e in enumerate(events[:boundary]) if e[:2] == ["sync", "journal"] and e[-1] == 0]
        need(dbwrites and journals and jsyncs and rel_idx < min(dbwrites) and
             max(journals) < max(jsyncs) < min(dbwrites) <= max(dbwrites) < boundary < ret,
             f"{mode} journal/DB ordering")
        db_fd = events[boundary][2]
        need(all(events[i][2] == db_fd and events[i][3] == BLOCK and events[i][4] % BLOCK == 0 and
                 events[i][-1] == BLOCK for i in dbwrites), f"{mode} DB page writes")
        need(sum(events[i][4] == 0 for i in dbwrites) == 1, f"{mode} missing/dup page-0 write")
        need(not any(e[0] in ("unlink", "truncate") for e in events[:boundary]), f"{mode} early unlink/truncate")
        if fault:
            need(errors and errors[0] == boundary and events[boundary][-1] == "EIO",
                 "first error must be real DB sync EIO")
        else:
            ac = events.index(["mark", "after-commit"])
            unlinks = [i for i, e in enumerate(events) if e[:2] == ["unlink", "journal"]]
            need(not errors and len(syncs) == 1 and len(unlinks) == 1 and boundary < unlinks[0] < ac,
                 "control commit ordering")
        return dict(lease_fd=lfd, first_db_sync=events[boundary][3],
                    errno="EIO" if fault else None,
                    db_writes_before_sync=len(dbwrites), selected_offset=0,
                    subsequent_io_errors=len(errors) - int(fault),
                    application_retry=False, pack_verified=True)
    if mode == "pinned-read":
        need(m == ["lease-open", "lease-acquired", "read-entry", "pack-verified",
                   "read-returned", "lease-released"], "pinned-read marks")
        lfd, oi, fi, lc = _require_lease_fd(events, "LOCK_SH|LOCK_NB")
        acq = events.index(["mark", "lease-acquired"])
        ret = events.index(["mark", "read-returned"])
        rel = events.index(["mark", "lease-released"])
        db_opens = [(i, e) for i, e in enumerate(events) if e[:2] == ["open", "db"]]
        db_closes = [i for i, e in enumerate(events) if e[:2] == ["close", "db"]]
        need(len(db_opens) == 1 and "O_RDONLY" in db_opens[0][1][3] and "O_RDWR" not in db_opens[0][1][3] and
             len(db_closes) == 1 and oi < fi < acq < db_opens[0][0] < db_closes[0] < ret < lc < rel,
             "pinned-read RO lifetime")
        need(not _mutations(events) and not any(e[:2] == ["open", "journal"] for e in events) and
             not any(failed(e) for e in events if e[0] != "flock"), "pinned-read mutated")
        return dict(lease_fd=lfd, db_writes=0, db_opens=1, pack_verified=True)
    if mode in ("reconcile-exact", "reconcile-changed"):
        need(m == ["entry", "returned"], f"{mode} marks")
        db_opens = [e for e in events if e[:2] == ["open", "db"]]
        need(len(db_opens) == 1 and "O_RDONLY" in db_opens[0][3] and "O_RDWR" not in db_opens[0][3],
             f"{mode} RO db open")
        j_opens = [e for e in events if e[:2] == ["open", "journal"]]
        if hot:
            need(j_opens and all("O_RDONLY" in e[3] and "O_RDWR" not in e[3] for e in j_opens),
                 f"{mode} hot journal must be inspected RO")
        else:
            need(not j_opens, f"{mode} unexpected journal open")
        need(not _mutations(events) and not any(failed(e) for e in events), f"{mode} mutated/errored")
        return dict(db_writes=0, db_syncs=0, journal_unlinks=0, hot_journal_seen=bool(j_opens))
    # engine-recover
    need(m == ["lease-open", "lease-acquired", "recover-entry", "recover-returned", "lease-released"],
         "engine-recover marks")
    lfd, oi, fi, lc = _require_lease_fd(events, "LOCK_EX|LOCK_NB")
    acq = events.index(["mark", "lease-acquired"])
    ret = events.index(["mark", "recover-returned"])
    rel = events.index(["mark", "lease-released"])
    db_opens = [(i, e) for i, e in enumerate(events) if e[:2] == ["open", "db"]]
    db_closes = [i for i, e in enumerate(events) if e[:2] == ["close", "db"]]
    need(len(db_opens) == 1 and "O_RDWR" in db_opens[0][1][3] and len(db_closes) == 1 and
         oi < fi < acq < db_opens[0][0] < db_closes[0] < ret < lc < rel,
         "engine-recover lease/db lifetime")
    need(not any(failed(e) for e in events if e[0] != "flock"), "engine-recover unexpected error")
    muts = [(i, e) for i, e in enumerate(events) if e[0] in ("write", "sync", "truncate", "unlink")]
    writes = [i for i, e in muts if e[:2] == ["write", "db"]]
    jsyncs = [i for i, e in muts if e[:2] == ["sync", "journal"]]
    dsyncs = [i for i, e in muts if e[:2] == ["sync", "db"]]
    unlinks = [i for i, e in muts if e[:2] == ["unlink", "journal"]]
    need(len(jsyncs) == 1 and len(writes) == 6 and len(dsyncs) == 1 and len(unlinks) == 1,
         f"engine-recover mut counts: js={len(jsyncs)} w={len(writes)} ds={len(dsyncs)} u={len(unlinks)}")
    need(jsyncs[0] < min(writes) <= max(writes) < dsyncs[0] < unlinks[0],
         "engine-recover rollback ordering")
    need(sorted(events[i][4] // BLOCK + 1 for i in writes) == [1, 2, 6, 7, 8, 9],
         "engine-recover restored page numbers")
    need(all(events[i][3] == BLOCK and events[i][-1] == BLOCK for i in writes),
         "engine-recover write sizes")
    need(not any(i > unlinks[0] for i, e in muts if e[0] != "unlink"), "I/O after journal unlink")
    return dict(lease_fd=lfd, db_writes=6, db_syncs=1, journal_syncs=1, journal_unlinks=1)
