"""Independent positive trace witness. Managed close alone is insufficient."""
import re
from integrated_crash_oracle import require


def witness(traces, path):
    events = []
    tag = r"(?P<fd>\d+)<" + re.escape(str(path)) + r">"
    stamp = r"(?P<ts>\d+\.\d+) "
    for trace in traces:
        for raw in trace.splitlines():
            line = raw.strip()
            if f"<{path}>" not in line:
                continue
            opened = re.fullmatch(stamp + r'openat\([^,]+, "' + re.escape(str(path)) +
                                  r'", (?P<flags>[^)]*)\)\s+= ' + tag, line)
            closed = re.fullmatch(stamp + r"close\(" + tag + r"\)\s+= 0", line)
            synced = re.fullmatch(stamp + r"fsync\(" + tag + r"\)\s+= 0", line)
            written = re.fullmatch(stamp + r"pwrite64\(" + tag +
                                   r", .*, (?P<count>\d+), (?P<offset>\d+)\)\s+= (?P<ret>\d+)", line)
            value = None
            if opened:
                flags = set(opened["flags"].split(",")[0].split("|"))
                if {"O_RDWR","O_CREAT","O_EXCL"} <= flags and "O_TRUNC" not in flags:
                    kind = "create"
                elif "O_RDWR" in flags and not flags & {"O_CREAT","O_TRUNC","O_APPEND"}:
                    kind = "writer"
                elif "O_RDONLY" in flags and not flags & {"O_CREAT","O_TRUNC","O_RDWR","O_WRONLY"}:
                    kind = "reader"
                else:
                    raise ValueError("unexpected ledger open flags")
                match = opened
            elif closed:
                kind, match = "close", closed
            elif synced:
                kind, match = "sync", synced
            elif written:
                require(int(written["count"]) == int(written["ret"]) == 192, "short append")
                kind, match, value = "write", written, int(written["offset"])
            else:
                raise ValueError("unexpected ledger syscall: " + line)
            events.append((match["ts"],kind,match["fd"],value))
    events.sort()
    require(len({e[0] for e in events}) == len(events), "ambiguous trace order")
    expected = ["create","sync","close","reader","close"] + [
        "writer","write","sync","close","reader","close"] * 2
    require([e[1] for e in events] == expected, "wrong ledger syscall sequence")
    for start, stop in ((0,3),(3,5),(5,9),(9,11),(11,15),(15,17)):
        require(len({e[2] for e in events[start:stop]}) == 1, "fd lifetime differs")
    require([e[3] for e in events if e[1]=="write"] == [0,192], "append offsets differ")
    return dict(exclusive_create=True, file_fsyncs=3, native_closes=6, append_offsets=[0,192])
