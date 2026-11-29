"""Strict journal geometry, actual directory syscall and lifecycle witnesses."""
import re
from integrated_crash_oracle import require

BLOCK = 4096
SIZE = 16 * 1024 * 1024
JOURNAL_BLOCKS = 1024
SECTORS = SIZE // 512


def mount_policy(visible, effective):
    """Require positive effective policy, not a default-suppressing mount listing."""
    listed = visible.split(",")
    full = effective.splitlines()
    for options in (listed, full):
        require(options.count("rw") == 1 and "ro" not in options and
                "emergency_ro" not in options and "shutdown" not in options,
                "filesystem is not unambiguously writable")
    for key, expected in (("errors", "errors=remount-ro"), ("commit", "commit=600")):
        def values(options):
            return [option for option in options
                    if option == key or option.startswith(key + "=")]
        require(values(full) == [expected], "unexpected effective " + key + " policy")
        observed = values(listed)
        require(not observed or observed == [expected], "conflicting listed " + key + " policy")
    require("commit=600" in listed, "missing non-default listed commit interval")


def journal_extent(header, inode):
    require(re.search(r"^Block size:\s+4096\s*$", header, re.M) is not None and
            re.search(r"^Journal inode:\s+8\s*$", header, re.M) is not None and
            re.search(r"^Filesystem features:.*\bhas_journal\b", header, re.M) is not None and
            re.search(r"^Block count:\s+4096\s*$", header, re.M) is not None,
            "not the intended internal-journal filesystem")
    require(re.search(r"^Inode:\s+8\s+Type:\s+regular\b", inode, re.M) is not None and
            re.search(r"\bSize:\s+4194304\b", inode) is not None,
            "unexpected journal inode or size")
    # Only one ordinary contiguous extent, no external journal or extent tree.
    # Refuse more complex layouts instead of guessing metadata locations.
    marker = inode.split("EXTENTS:\n")
    require(len(marker) == 2, "missing or ambiguous journal extents")
    extent = re.fullmatch(r"\s*\(0-1023\):(\d+)-(\d+)\s*", marker[1])
    require(extent is not None, "noncontiguous or unexpected journal extent")
    start, end = map(int, extent.groups())
    require(0 < start <= end and end - start + 1 == JOURNAL_BLOCKS and
            (end + 1) * BLOCK < SIZE, "journal extent outside private mapping")
    return start, JOURNAL_BLOCKS


def journal_table(identity, start, count):
    require(re.fullmatch(r"\d+:\d+", identity) is not None and
            count == JOURNAL_BLOCKS and start > 0 and (start + count) * BLOCK < SIZE,
            "invalid journal table geometry")
    first, length = start * 8, count * 8
    return (f"0 {first} linear {identity} 0\n"
            f"{first} {length} error\n"
            f"{first+length} {SECTORS-first-length} linear {identity} {first+length}")


def worker(result, fault):
    require(result == dict(kind="native-directory-eio", mode="fault" if fault else "control",
                           entry_created=True,
                           state="FailedAfterOpenAttempt" if fault else "BarrierObserved",
                           attempted="Flush" if fault else "Close",
                           completed="ValidateDirectory" if fault else "Close",
                           owned=True, close_attempted=True, closed=True,
                           operation="fsync" if fault else None, domain="errno" if fault else None,
                           errno=5 if fault else 0), "directory barrier lifecycle differs")


def syscall_witness(traces, directory, fault):
    # The actual directory fd must be opened O_DIRECTORY, then used for
    # exactly one fsync, then closed once. A distinct successful entry
    # create/close must precede it. No trace injection or retry.
    path = str(directory)
    entry = path + ("/fault-entry" if fault else "/control-entry")
    tag = r"(?P<fd>\d+)<" + re.escape(path) + r">"
    child_tag = r"(?P<fd>\d+)<" + re.escape(entry) + r">"
    time = r"(?P<ts>\d+\.\d+) "
    open_dir = re.compile(time + r'openat\([^,]+, "' + re.escape(path) +
                          r'", (?P<flags>[^)]*)\)\s+= ' + tag)
    open_child = re.compile(time + r'openat\([^,]+, "' + re.escape(entry) +
                            r'", (?P<flags>[^)]*)\)\s+= ' + child_tag)
    sync = re.compile(time + r"fsync\(" + tag + r"\)\s+= " +
                      (r"-1 EIO \([^)]*\)" if fault else r"0"))
    close_dir = re.compile(time + r"close\(" + tag + r"\)\s+= 0")
    close_child = re.compile(time + r"close\(" + child_tag + r"\)\s+= 0")
    events = []
    for trace in traces:
        for line in trace.splitlines():
            line = line.strip()
            # Other runtime fds and unrelated directory opens are irrelevant.
            # All fsync/fdatasync on the target directory or entry are strict.
            if f"<{path}>" not in line and f"<{entry}>" not in line:
                continue
            for kind, regex in (("entry-open", open_child), ("entry-close", close_child),
                                ("dir-open", open_dir), ("dir-fsync", sync), ("dir-close", close_dir)):
                match = regex.fullmatch(line)
                if match:
                    flags = match.groupdict().get("flags", "")
                    if kind == "entry-open":
                        require("O_CREAT" in flags and "O_EXCL" in flags, "not exclusive create")
                    if kind == "dir-open":
                        require("O_DIRECTORY" in flags and "O_RDONLY" in flags, "not a directory open")
                    events.append((match["ts"], kind, match["fd"]))
                    break
            else:
                raise ValueError("unexpected target syscall: " + line)
    events.sort()
    require(len({e[0] for e in events}) == len(events) and
            [e[1] for e in events] == ["entry-open", "entry-close", "dir-open", "dir-fsync", "dir-close"] and
            events[0][2] == events[1][2] and events[2][2] == events[3][2] == events[4][2],
            "missing or ambiguous ordered directory syscall witness")
    return dict(entry_create=True, same_directory_fd=True, fsync_errno=5 if fault else 0,
                close_confirmed=True)
