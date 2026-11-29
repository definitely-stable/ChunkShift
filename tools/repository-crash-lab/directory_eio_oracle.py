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


def validate_extents(extents):
    # At most four ordinary inline inode extents; no external extent-tree
    # blocks, gaps, overlap or inferred physical addresses.
    require(1 <= len(extents) <= 4, "unsupported journal extent count")
    logical = 0
    physical = []
    for offset, start, count in extents:
        require(offset == logical and count > 0 and start > 0 and
                (start + count) * BLOCK < SIZE, "invalid journal extent geometry")
        logical += count
        physical.append((start, start + count))
    require(logical == JOURNAL_BLOCKS, "incomplete logical journal")
    physical.sort()
    require(all(left[1] <= right[0] for left, right in zip(physical, physical[1:])),
            "overlapping physical journal extents")
    return physical


def journal_extents(header, inode):
    require(re.search(r"^Block size:\s+4096\s*$", header, re.M) is not None and
            re.search(r"^Journal inode:\s+8\s*$", header, re.M) is not None and
            re.search(r"^Filesystem features:.*\bhas_journal\b", header, re.M) is not None and
            re.search(r"^Block count:\s+4096\s*$", header, re.M) is not None,
            "not the intended internal-journal filesystem")
    require(re.search(r"^Inode:\s+8\s+Type:\s+regular\b", inode, re.M) is not None and
            re.search(r"\bSize:\s+4194304\b", inode) is not None,
            "unexpected journal inode or size")
    marker = inode.split("EXTENTS:\n")
    require(len(marker) == 2, "missing or ambiguous journal extents")
    extents = []
    for field in marker[1].strip().split(","):
        extent = re.fullmatch(r"\s*\((\d+)(?:-(\d+))?\):(\d+)(?:-(\d+))?\s*", field)
        require(extent is not None, "unsupported journal extent syntax")
        first, last, start, end = extent.groups()
        first, last = int(first), int(last or first)
        start, end = int(start), int(end or start)
        require(last >= first and end - start == last - first, "journal extent length differs")
        extents.append((first, start, last - first + 1))
    validate_extents(extents)
    return extents


def journal_table(identity, extents):
    require(re.fullmatch(r"\d+:\d+", identity) is not None, "invalid backing identity")
    physical = validate_extents(extents)
    # Coalesce only adjacent physical journal blocks, never the intervening
    # nonjournal sectors. Device mapper table must cover the exact image.
    merged = []
    for start, end in physical:
        if merged and merged[-1][1] == start:
            merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))
    rows = []
    cursor = 0
    for start, end in merged:
        first, limit = start * 8, end * 8
        if first > cursor:
            rows.append(f"{cursor} {first-cursor} linear {identity} {cursor}")
        rows.append(f"{first} {limit-first} error")
        cursor = limit
    rows.append(f"{cursor} {SECTORS-cursor} linear {identity} {cursor}")
    return "\n".join(rows)


def journal_bytes(image, extents):
    validate_extents(extents)
    require(len(image) == SIZE, "wrong backing image extent")
    return b"".join(image[start*BLOCK:(start+count)*BLOCK]
                    for _, start, count in extents)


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
