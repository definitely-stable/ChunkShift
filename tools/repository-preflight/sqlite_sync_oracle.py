"""Fail-closed, single-process Linux trace oracle; no candidate imports.

The trace is an observation of successful syscalls on identified paths and
descriptor lifetimes, not proof of device persistence or all schedules.
"""
import json
import re

CALL = re.compile(r"([a-zA-Z0-9_]+)\((.*)\)\s+= (.*)")
FD = re.compile(r"(\d+)<([^<>]+)>")
FIRST_FD = re.compile(r"(close|write|writev|pwrite64|pwritev|pwritev2|fsync|fdatasync|ftruncate)\((\d+)(?=[<,)])")
MARK = re.compile(r'1(?:<[^>]+>)?, "CS_MARK:([a-z-]+)\\n", (\d+)')
META = {"access", "faccessat", "faccessat2", "stat", "lstat", "statx",
        "newfstatat", "fstatat64", "fstat", "readlink", "readlinkat", "getcwd"}


def need(ok, message):
    if not ok:
        raise AssertionError(message)


def parse_trace(raw, directory):
    need(re.fullmatch(r"/[A-Za-z0-9_./-]+", directory) is not None
         and not directory.endswith("/"), "unsupported trace path")
    objects = {directory: "directory", directory+"/resource.db": "db",
               directory+"/resource.db-journal": "journal"}
    active = {}
    events = []
    need(len(raw) <= 2*1024*1024, "trace cap")
    for line in raw.splitlines():
        # Include every target-referencing call; do not silently drop malformed
        # target lines, even outside the expected transaction marker window.
        fd_call = FIRST_FD.match(line)
        relevant = directory in line or (fd_call is not None and fd_call[2] in active)
        marker = "CS_MARK:" in line and line.startswith("write(1")
        launching = line.startswith(("execve(", "execveat("))
        if not (relevant or marker or launching):
            continue
        match = CALL.fullmatch(line)
        need(match is not None, "malformed target call: "+line[:200])
        name, args, result = match.groups()
        if launching:
            # %file includes execve. Bind the real initial worker argv,
            # including the database path, mode and canonical command.
            launch = re.search(r'"[^"]*/run_sqlite_sync_order\.py", "--worker", "'+
                               re.escape(directory+"/resource.db")+
                               r'", "(FULL|EXTRA)", ("(?:\\.|[^"\\])*")\],',args)
            need(not events and name=="execve" and result=="0" and launch is not None,
                 "unexpected worker exec")
            mode, quoted = launch.groups()
            try:
                command_text = json.loads(quoted)
                cmd = json.loads(command_text)
                need(command_text==json.dumps(cmd,sort_keys=True,separators=(",",":"),
                                             ensure_ascii=True,allow_nan=False),"noncanonical worker argv")
            except (TypeError, ValueError) as exc:
                raise AssertionError("unparseable worker command") from exc
            events.append(["launch", mode, cmd])
            continue
        if marker:
            m = MARK.fullmatch(args)
            need(name == "write" and m is not None, "malformed marker")
            phase, count = m.groups()
            need(int(count) == len("CS_MARK:"+phase+"\n") and result == count, "short marker write")
            events.append(["mark", phase])
            continue
        if name in META:
            # SQLite probes missing journal/WAL and non-symlink components.
            need(not result.startswith("-1 ") or result.startswith(("-1 ENOENT ", "-1 EINVAL ")),
                 "unexpected target metadata error")
            continue
        if name in ("open", "openat"):
            m = FD.fullmatch(result)
            need(m is not None, "target open failed or unannotated")
            fd, path = m.groups()
            need(path in objects and fd not in active and ('"'+path+'"') in args,
                 "unbound target open")
            kind = objects[path]
            if kind == "journal":
                need("O_CREAT" in args and "O_RDWR" in args, "journal open flags")
            elif kind == "directory":
                need("O_RDONLY" in args and "O_CREAT" not in args and "O_TRUNC" not in args,
                     "directory open flags")
            else:
                need("O_CREAT" not in args and "O_TRUNC" not in args, "database open flags")
            active[fd] = path
            events.append(["open", kind, int(fd)])
            continue
        if name in ("unlink", "unlinkat"):
            journal = directory+"/resource.db-journal"
            need('"'+journal+'"' in args and result == "0", "unexpected target unlink")
            # ARM64 libc uses unlinkat; strace -yy may annotate the
            # AT_FDCWD sentinel with its absolute current-directory path.
            # The target remains an exact absolute journal path, flags zero.
            direct = name=="unlink" and args=='"'+journal+'"'
            at = name=="unlinkat" and re.fullmatch(
                r'AT_FDCWD(?:</[A-Za-z0-9_./-]*>)?, "'+re.escape(journal)+r'", 0',args) is not None
            need(direct or at,"unsupported unlink arguments")
            events.append(["unlink", "journal"])
            continue
        # For descriptor operations the annotation and active open must both
        # identify the target. An integer FD alone is never sufficient.
        m = FD.match(args)
        need(m is not None, "unbound target descriptor: "+line[:200])
        fd, path = m.groups()
        need(path in objects and active.get(fd) == path, "descriptor lifetime/path")
        kind = objects[path]
        tail = args[m.end():]
        if name == "close":
            need(not tail and result == "0", "close failed")
            del active[fd]
            events.append(["close", kind, int(fd)])
        elif name in ("fsync", "fdatasync"):
            need(not tail and result == "0", "sync failed")
            events.append(["sync", kind, int(fd), name])
        elif name in ("pwrite64", "write"):
            need(kind in ("db", "journal"), "write to directory")
            if name == "pwrite64":
                size = re.search(r", (\d+), (\d+)$", tail)
                need(size is not None, "unsupported pwrite arguments")
                count, offset = map(int, size.groups())
            else:
                size = re.search(r", (\d+)$", tail)
                need(size is not None, "unsupported write arguments")
                count, offset = int(size[1]), None
            need(count > 0 and result == str(count), "short/failed target write")
            events.append(["write", kind, int(fd), count, offset])
        else:
            raise AssertionError("unexpected target syscall: "+line[:200])
    need(not active, "unclosed target descriptor")
    need(events and events[0][0]=="launch","missing worker exec")
    return events


def qualify(events, sync_mode, expected_markers, committed, command):
    need(sync_mode in ("FULL", "EXTRA"), "mode")
    need(events and json.dumps(events[0],sort_keys=True)==json.dumps(["launch",sync_mode,command],sort_keys=True) and
         sum(e[0]=="launch" for e in events)==1,"launch binding")
    actual_markers = [e[1] for e in events if e[0] == "mark"]
    need(actual_markers == expected_markers, "marker population/order")
    mark = {e[1]: i for i,e in enumerate(events) if e[0] == "mark"}
    need(len(mark) == len(actual_markers), "duplicate markers")

    def indices(action, kind):
        return [i for i,e in enumerate(events) if e[:2] == [action,kind]]
    dw, jw = indices("write","db"), indices("write","journal")
    ds, js, dirs = indices("sync","db"), indices("sync","journal"), indices("sync","directory")
    unlinks = indices("unlink","journal")
    db_open, journal_open = indices("open","db"), indices("open","journal")
    need(len(db_open) == 1 and mark["entry"] < db_open[0] < mark["returned"], "database open window")
    need(all(mark["entry"] < i < mark["returned"] for i,e in enumerate(events) if e[0] not in ("mark","launch")),
         "target call outside worker operation")
    if not committed:
        need(not (dw or jw or ds or js or dirs or unlinks or journal_open), "noncommit mutated/synced target")
        need(not indices("open","directory"), "noncommit opened directory")
    else:
        need(all((dw,jw,ds,js)) and len(unlinks) == len(journal_open) == 1,
             "missing/ambiguous commit I/O")
        locked, begin, end = (mark[x] for x in ("locked","before-commit","after-commit"))
        unlink = unlinks[0]
        # No cache spill is admitted in these deliberately tiny fixtures.
        need(locked < journal_open[0] < min(jw) <= max(jw) < max(js) < min(dw),
             "journal-before-data ordering")
        need(begin < min(dw) <= max(dw) < max(ds) < unlink < end,
             "database-before-unlink ordering")
        need(all(locked < i < unlink for i in jw+js+dw+ds), "unexpected I/O window")
        need(all(locked < i < end for i in dirs), "directory sync window")
        post = [i for i in dirs if i > unlink]
        need(len(post) == (1 if sync_mode == "EXTRA" else 0), "post-unlink directory sync count")
        need(all(unlink < i < end for i in post), "post-unlink directory sync order")
    return dict(db_writes=len(dw), journal_writes=len(jw), db_syncs=len(ds),
                journal_syncs=len(js), directory_syncs=len(dirs), journal_unlinks=len(unlinks),
                post_unlink_directory_syncs=sum(i > unlinks[0] for i in dirs) if unlinks else 0)
