"""Independent bounded ext4 internal-journal barrier EIO witness; no backend imports."""
from hashlib import sha256
import re
import struct

from sqlite_db_sync_eio_oracle import (
    BLOCK, SIZE, COMMAND, SETUP, PREFIX, CONFIG, canonical, need, extent, tables,
    prediction, trace_events, checkpoint, marks, failed, reply_expected,
    qualify as qualify_database, NONCLAIMS as BASE_NONCLAIMS,
)
from sqlite_journal_sync_eio_oracle import (
    SECTOR, RECORD, HEADER, parked_records, write_layout, write_payloads,
    checksum, db_offsets, extract_db, mount_evidence,
)

QUALIFICATION = "SQLITE_EXT4_JOURNAL_BARRIER_EIO_ONLY"
JOURNAL_BLOCKS = 1024
SECTORS = SIZE // 512
JBD2_MAGIC = bytes.fromhex("c03b3998")
NONCLAIMS = dict(
    BASE_NONCLAIMS,
    ext4_journal_barrier_only=True,
    arbitrary_journal_fault_qualified=False,
    journal_creation_fault_qualified=False,
    directory_fault_qualified=False,
    dirty_filesystem_recovery_qualified=False,
    filesystem_replay_qualified=False,
    post_fault_recovery_qualified=False,
    preflushed_fixture=True,
)


def normalize_table(raw):
    return " ".join(raw.split())


def validate_ext4_journal_extents(extents):
    need(1 <= len(extents) <= 4, "unsupported journal extent count")
    logical = 0
    physical = []
    for item in extents:
        need(len(item) == 3 and all(type(x) is int for x in item), "invalid journal extent tuple")
        offset, start, count = item
        need(offset == logical and count > 0 and start > 0 and (start + count) * BLOCK < SIZE,
             "invalid journal extent geometry")
        logical += count
        physical.append((start, start + count))
    need(logical == JOURNAL_BLOCKS, "incomplete logical journal")
    physical.sort()
    need(all(left[1] <= right[0] for left, right in zip(physical, physical[1:])),
         "overlapping physical journal extents")
    return physical


def ext4_journal_extents(header, inode):
    need(re.search(r"^Block size:\s+4096\s*$", header, re.M) is not None and
         re.search(r"^Journal inode:\s+8\s*$", header, re.M) is not None and
         re.search(r"^Filesystem features:.*\bhas_journal\b", header, re.M) is not None and
         re.search(r"^Block count:\s+4096\s*$", header, re.M) is not None,
         "not the intended internal-journal filesystem")
    need(re.search(r"^Inode:\s+8\s+Type:\s+regular\b", inode, re.M) is not None and
         re.search(r"\bSize:\s+4194304\b", inode) is not None,
         "unexpected journal inode or size")
    marker = inode.split("EXTENTS:\n")
    need(len(marker) == 2, "missing or ambiguous journal extents")
    extents = []
    for field in marker[1].strip().split(","):
        m = re.fullmatch(r"\s*\((\d+)(?:-(\d+))?\):(\d+)(?:-(\d+))?\s*", field)
        need(m is not None, "unsupported journal extent syntax")
        first, last, start, end = m.groups()
        first, last = int(first), int(last or first)
        start, end = int(start), int(end or start)
        need(last >= first and end - start == last - first, "journal extent length differs")
        extents.append((first, start, last - first + 1))
    validate_ext4_journal_extents(extents)
    return extents


def ext4_journal_table(identity, extents):
    need(re.fullmatch(r"\d+:\d+", identity) is not None, "invalid backing identity")
    physical = validate_ext4_journal_extents(extents)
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
            rows.append(f"{cursor} {first - cursor} linear {identity} {cursor}")
        rows.append(f"{first} {limit - first} error")
        cursor = limit
    rows.append(f"{cursor} {SECTORS - cursor} linear {identity} {cursor}")
    return "\n".join(rows)


def ext4_journal_bytes(image, extents):
    validate_ext4_journal_extents(extents)
    need(len(image) == SIZE, "wrong backing image extent")
    return b"".join(image[start * BLOCK:(start + count) * BLOCK]
                    for _, start, count in extents)


def disjoint_from_ext4_journal(byte_offsets, extents):
    physical = validate_ext4_journal_extents(extents)
    for off in byte_offsets:
        need(type(off) is int and 0 < off and off % BLOCK == 0 and off + BLOCK <= SIZE,
             "invalid byte offset")
        block = off // BLOCK
        need(all(not (start <= block < end) for start, end in physical),
             "offset overlaps ext4 internal journal")


def superblock_state(image):
    need(len(image) == SIZE, "image size")
    need(struct.unpack_from("<H", image, 1024 + 56)[0] == 0xef53, "ext4 magic")
    return struct.unpack_from("<H", image, 1024 + 58)[0]


def qualify_ext4_journal(raw, parked_raw, directory, mode, journal, before):
    need(mode in ("control", "fault"), "mode")
    fault = mode == "fault"
    nonce, records = parked_records(journal, before)
    park = trace_events(parked_raw, directory, mode, partial=True)
    checkpoint(park)
    events = trace_events(raw, directory, mode)
    need(raw.startswith(parked_raw) and events[:len(park)] == park, "parked raw/parsed trace prefix")
    need(marks(events) == PREFIX + ["released"] + ([] if fault else ["after-commit"]) + ["returned"]
         and events[-1] == ["mark", "returned"], "transaction lifecycle")
    release = events.index(["mark", "released"])
    js = [i for i, e in enumerate(events) if e[:2] == ["sync", "journal"]]
    need(js and release < js[0], "journal sync population/order")
    first = js[0]
    fd = events[first][2]
    pw = [e for e in park if e[:2] == ["write", "journal"]]
    need([tuple(e[3:5]) for e in pw] == write_layout(records) and
         all(e[2] == fd and e[-1] == e[3] for e in pw), "parked journal write layout")
    all_records = records + [1]
    expected_payloads = [(fd, 0, SECTOR, journal[:256])]
    for i, num in enumerate(all_records):
        off = SECTOR + i * RECORD
        page = before[(num - 1) * BLOCK:num * BLOCK]
        expected_payloads.extend((
            (fd, off, 4, num.to_bytes(4, "big")),
            (fd, off + 4, BLOCK, page[:256]),
            (fd, off + 4 + BLOCK, 4, checksum(nonce, page).to_bytes(4, "big")),
        ))
    need(write_payloads(parked_raw, directory + "/resource.db-journal") == expected_payloads[:-3],
         "parked write payloads")
    errors = [i for i, e in enumerate(events) if failed(e)]
    if fault:
        need(events[first][-1] == "EIO", "first journal sync must fail with EIO")
        writes = [i for i, e in enumerate(events[:first]) if e[:2] == ["write", "journal"]]
        need([tuple(events[i][3:5]) for i in writes] == write_layout(all_records) and
             all(events[i][2] == fd and events[i][-1] == events[i][3] for i in writes), "sixth record write layout")
        need(release < writes[-3] < writes[-2] < writes[-1] < first,
             "sixth record must precede first journal sync")
        need(not any(e[:2] == ["sync", "directory"] for e in events[:first + 1]),
             "directory sync before first journal sync fault")
        need(not any(e[0] in ("unlink", "truncate") for e in events[:first + 1]),
             "early unlink/truncate")
        need(not any(e[1] == "db" and e[0] in ("write", "sync", "truncate")
                     for e in events if len(e) >= 2),
             "DB mutated/synced during ext4 journal barrier fault")
        boundary_lines = []
        sync_pattern = re.compile(
            r"(?:fsync|fdatasync)\(" + str(fd) + r"<" +
            re.escape(directory + "/resource.db-journal") + r">\)"
        )
        seen = 0
        for line in raw.splitlines():
            boundary_lines.append(line)
            if sync_pattern.match(line):
                seen += 1
                if seen == 1:
                    break
        need(seen == 1, "raw boundary binding")
        need(write_payloads("\n".join(boundary_lines), directory + "/resource.db-journal") ==
             expected_payloads, "journal shown page/checksum payload before fault")
        need(errors and errors[0] == first, "first target failure must be first journal sync EIO")
        need(any(e == ["unlink", "journal", "EROFS"] for e in events[first + 1:]),
             "missing post-abort EROFS journal unlink")
        return dict(
            journal_fd=fd,
            first_sync=events[first][3],
            second_sync=None,
            errno="EIO",
            parked_records=records,
            commit_records=all_records,
            directory_syncs_before_fault=0,
            db_writes_total=0,
            post_abort_erofs=True,
            subsequent_io_errors=len(errors) - 1,
            tail=events[first + 1:],
            application_retry=False,
        )
    need(len(js) == 2 and release < js[0] < js[1], "control journal sync population/order")
    second = js[1]
    need(events[first][-1] == 0 and events[second][2] == fd and events[second][-1] == 0,
         "control journal sync results")
    writes = [i for i, e in enumerate(events[:second]) if e[:2] == ["write", "journal"]]
    expected = write_layout(all_records) + [(12, 0)]
    need([tuple(events[i][3:5]) for i in writes] == expected and
         all(events[i][2] == fd and events[i][-1] == events[i][3] for i in writes), "control journal write layout")
    need(release < writes[-4] < writes[-3] < writes[-2] < first < writes[-1] < second,
         "control sixth record/first sync/header/second sync")
    dirs = [i for i, e in enumerate(events[:second]) if e[:2] == ["sync", "directory"]]
    need(len(dirs) == 1 and first < dirs[0] < writes[-1] and events[dirs[0]][-1] == 0,
         "control directory sync between journal flush and header")
    need(not any(e[1] == "db" and e[0] in ("write", "sync", "truncate")
                 for e in events[:second] if len(e) >= 2) and
         not any(e[0] in ("unlink", "truncate") for e in events[:second]),
         "control early DB mutation/unlink")
    boundary_lines = []
    sync_pattern = re.compile(
        r"(?:fsync|fdatasync)\(" + str(fd) + r"<" +
        re.escape(directory + "/resource.db-journal") + r">\)"
    )
    seen = 0
    for line in raw.splitlines():
        boundary_lines.append(line)
        if sync_pattern.match(line):
            seen += 1
            if seen == 2:
                break
    need(seen == 2, "control raw boundary binding")
    need(write_payloads("\n".join(boundary_lines), directory + "/resource.db-journal") ==
         expected_payloads + [(fd, 0, 12, HEADER)], "control journal payloads")
    need(not errors, "unexpected control error")
    qualify_database(events, park, False)
    dbwrites = [e for e in events if e[:2] == ["write", "db"]]
    need(sorted(e[4] // BLOCK + 1 for e in dbwrites) == sorted(all_records),
         "positive DB writes bind journal pages")
    return dict(
        journal_fd=fd,
        first_sync=events[first][3],
        second_sync=events[second][3],
        errno=None,
        parked_records=records,
        commit_records=all_records,
        directory_syncs_before_fault=None,
        db_writes_total=len(dbwrites),
        post_abort_erofs=False,
        subsequent_io_errors=0,
        tail=events[second + 1:],
        application_retry=False,
    )


def physical_ext4_witness(image, offsets, extents, before, after, fault):
    disjoint_from_ext4_journal(offsets, extents)
    state = superblock_state(image)
    if fault:
        need((state & 2) != 0, "fault superblock missing error flag")
    else:
        need(state == 1, "control superblock not clean")
    data = extract_db(image, offsets)
    expected = before if fault else after
    need(expected is not None and data == expected, "full physical database bytes")
    jb = ext4_journal_bytes(image, extents)
    need(jb[:4] == JBD2_MAGIC, "jbd2 magic mismatch")
    return dict(
        db_sha256=sha256(data).hexdigest(),
        ext4_journal_sha256=sha256(jb).hexdigest(),
        superblock_state=state,
        db_equals_before=data == before,
    )
