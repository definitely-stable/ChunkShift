"""Independent positive trace witness, including the held parent barrier."""
import re
from integrated_crash_oracle import require


def witness(traces, path, *, fault=False):
    events = []
    stamp = r"(?P<ts>\d+\.\d+) "
    targets = (("file", str(path)), ("parent", str(path.parent)))
    for trace in traces:
        for raw in trace.splitlines():
            line = raw.strip()
            for target, name in targets:
                # Match both fd annotations and exact quoted paths. A failed
                # open has no returned fd annotation and must not disappear.
                if f"<{name}>" not in line and f'"{name}"' not in line:
                    continue
                tag = r"(?P<fd>\d+)<" + re.escape(name) + r">"
                opened = re.fullmatch(stamp + r'openat\([^,]+, "' + re.escape(name) +
                                      r'", (?P<flags>[^)]*)\)\s+= ' + tag, line)
                closed = re.fullmatch(stamp + r"close\(" + tag + r"\)\s+= 0", line)
                synced = re.fullmatch(stamp + r"fsync\(" + tag + r"\)\s+= 0", line)
                sync_eio = re.fullmatch(stamp + r"fsync\(" + tag + r"\)\s+= -1 EIO \(Input/output error\)", line)
                written = re.fullmatch(stamp + r"pwrite64\(" + tag +
                                       r", .*, (?P<count>\d+), (?P<offset>\d+)\)\s+= (?P<ret>\d+)", line)
                value = None
                if opened:
                    flags = set(opened["flags"].split(",")[0].split("|"))
                    forbidden = {"O_TRUNC", "O_APPEND"}
                    if target == "parent":
                        require({"O_RDONLY", "O_DIRECTORY"} <= flags and
                                not flags & (forbidden | {"O_RDWR","O_WRONLY","O_CREAT","O_EXCL"}),
                                "unexpected parent flags")
                        kind = "parent-open"
                    elif {"O_RDWR","O_CREAT","O_EXCL"} <= flags and not flags & (forbidden | {"O_DIRECTORY"}):
                        kind = "create"
                    elif "O_RDWR" in flags and not flags & (forbidden | {"O_CREAT","O_EXCL","O_DIRECTORY"}):
                        kind = "writer"
                    elif "O_RDONLY" in flags and not flags & (forbidden | {"O_CREAT","O_EXCL","O_DIRECTORY","O_RDWR","O_WRONLY"}):
                        kind = "reader"
                    else:
                        raise ValueError("unexpected ledger open flags")
                    match = opened
                elif closed:
                    kind, match = ("parent-close" if target == "parent" else "close"), closed
                elif synced:
                    kind, match = ("parent-sync" if target == "parent" else "sync"), synced
                elif sync_eio and target == "file":
                    kind, match = "sync-eio", sync_eio
                elif written and target == "file":
                    require(int(written["count"]) == int(written["ret"]) == 192, "short append")
                    kind, match, value = "write", written, int(written["offset"])
                else:
                    raise ValueError("unexpected ledger syscall: " + line)
                # Integer microseconds, not lexicographic timestamp ordering.
                seconds, fraction = match["ts"].split(".")
                require(len(fraction) == 6, "unexpected timestamp precision")
                events.append((int(seconds)*1000000+int(fraction),kind,int(match["fd"]),value))
    events.sort()
    require(len({e[0] for e in events}) == len(events), "ambiguous trace order")
    expected = ["parent-open","create","sync","close","reader","close","parent-sync","parent-close"] + [
        "parent-open","writer","write","sync","close","reader","close","parent-close"]
    expected += (["parent-open","writer","write","sync-eio","close","parent-close"] if fault else
                 ["parent-open","writer","write","sync","close","reader","close","parent-close"])
    require([e[1] for e in events] == expected, "wrong ledger/parent syscall sequence")
    parent_fd = file_fd = None
    for _,kind,fd,_ in events:
        if kind == "parent-open":
            require(parent_fd is None and file_fd is None, "overlapping parent lifetime")
            parent_fd = fd
        elif kind == "parent-sync":
            require(fd == parent_fd and file_fd is None, "parent barrier on wrong lifetime")
        elif kind == "parent-close":
            require(fd == parent_fd and file_fd is None, "parent close on wrong lifetime")
            parent_fd = None
        elif kind in ("create","writer","reader"):
            require(parent_fd is not None and file_fd is None and fd != parent_fd, "overlapping fd lifetime")
            file_fd = fd
        else:
            require(fd == file_fd and parent_fd is not None, "file fd lifetime differs")
            if kind == "close":
                file_fd = None
    require(parent_fd is None and file_fd is None, "unclosed lifetime")
    require([e[3] for e in events if e[1]=="write"] == [0,192], "append offsets differ")
    if fault:
        return dict(exclusive_create=True,file_fsyncs=2,native_closes=5,append_offsets=[0,192],
                    parent_fsyncs=1,parent_closes=3,failed_fsync_errno=5)
    return dict(exclusive_create=True, file_fsyncs=3, native_closes=6,
                append_offsets=[0,192], parent_fsyncs=1, parent_closes=3)
