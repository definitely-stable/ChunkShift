"""Strict held-parent directory failure and complete-Pack witness."""
import re
from integrated_crash_oracle import NAME, PACK_BYTES, require, sha

MARKER = "barrier-entry"


def checkpoint(row, expected, pid, path):
    require(row == dict(kind="directory-checkpoint", pid=pid, path=str(path),
                        state="Running", attempted="FlushParentDirectory", completed="VerifyClosedObject",
                        owned=True, writer_closed=True, reader_closed=True, parent_owned=True,
                        parent_close_attempted=False, parent_closed=False, source_position=PACK_BYTES,
                        pack_sha256=sha(expected)), "invalid directory checkpoint")


def result(row, expected, fault):
    require(row == dict(kind="integrated-directory-eio", mode="fault" if fault else "control",
                        state="ReconciliationRequired" if fault else "ExperimentalPackPrepared",
                        attempted="FlushParentDirectory",
                        completed="VerifyClosedObject" if fault else "FlushParentDirectory",
                        owned=True, writer_closed=True, reader_closed=True, parent_owned=True,
                        parent_close_attempted=True, parent_closed=True, marker_created=True,
                        barrier_completed=not fault, source_open=True, source_position=PACK_BYTES,
                        pack_sha256=sha(expected), operation="fsync" if fault else None,
                        domain="errno" if fault else None, errno=5 if fault else 0),
            "unexpected directory lifecycle")


def trace_witness(traces, parent, fault):
    # Same held parent fd from before CreateNew through final fsync and close.
    # Candidate writer and readback may reuse a numeric descriptor after close.
    paths = {"parent": str(parent), "pack": str(parent / NAME), "marker": str(parent / MARKER)}
    events = []
    for trace in traces:
        for raw in trace.splitlines():
            line = raw.strip()
            for role, path in paths.items():
                tag = r"(?P<fd>\d+)<" + re.escape(path) + r">"
                if f"<{path}>" not in line:
                    continue
                stamp = r"(?P<ts>\d+\.\d+) "
                opened = re.fullmatch(stamp + r'openat\([^,]+, "' + re.escape(path) +
                                      r'", (?P<flags>[^)]*)\)\s+= ' + tag, line)
                closed = re.fullmatch(stamp + r"close\(" + tag + r"\)\s+= 0", line)
                synced = re.fullmatch(stamp + r"fsync\(" + tag +
                                      r"\)\s+= (?P<ret>0|-1 EIO \([^)]*\))", line)
                if opened:
                    flags = set(opened["flags"].split(",")[0].split("|"))
                    if role == "parent":
                        require({"O_DIRECTORY", "O_RDONLY"} <= flags, "parent open flags")
                        kind = "parent-open"
                    elif {"O_CREAT", "O_EXCL", "O_WRONLY"} <= flags:
                        kind = role + "-create"
                    else:
                        require(role == "pack" and "O_RDONLY" in flags and
                                not flags & {"O_CREAT", "O_TRUNC", "O_WRONLY", "O_RDWR"},
                                "unexpected target open flags")
                        kind = "pack-read"
                    match = opened
                elif closed:
                    kind, match = role + "-close", closed
                elif synced:
                    require(role != "marker" and (synced["ret"] != "0") == (role == "parent" and fault),
                            "unexpected sync result")
                    kind, match = role + "-sync", synced
                else:
                    raise ValueError("unexpected target syscall: " + line)
                events.append((match["ts"], kind, match["fd"]))
                break
    events.sort()
    require(len({e[0] for e in events}) == len(events), "ambiguous target syscall order")
    require([e[1] for e in events] == [
        "parent-open", "pack-create", "pack-sync", "pack-close", "pack-read", "pack-close",
        "marker-create", "marker-close", "parent-sync", "parent-close"], "wrong syscall sequence")
    fds = [e[2] for e in events]
    require(fds[0] == fds[8] == fds[9] and fds[1] == fds[2] == fds[3] and
            fds[4] == fds[5] and fds[6] == fds[7] and fds[0] not in fds[1:8],
            "descriptor lifetime differs")
    return dict(held_parent=True, file_fsync_errno=0, readback_closed=True,
                marker_created=True, directory_fsync_errno=5 if fault else 0, parent_closed=True)
