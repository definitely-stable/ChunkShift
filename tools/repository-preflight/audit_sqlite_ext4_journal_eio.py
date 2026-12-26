"""Replay ext4 internal-journal metadata, trace boundaries, and physical images."""
import argparse
from hashlib import sha256
from pathlib import Path
import re

from audit_protected_ref_sqlite import inspect
from audit_sqlite_db_sync_eio import load
from audit_sqlite_journal_sync_eio import inode
from sqlite_ext4_journal_eio_oracle import (
    BLOCK, SIZE, SECTORS, COMMAND, PREFIX, QUALIFICATION, NONCLAIMS, JBD2_MAGIC,
    canonical, need, extent, prediction, db_offsets, extract_db, parked_records,
    reply_expected, trace_events, mount_evidence, ext4_journal_extents,
    ext4_journal_table, ext4_journal_bytes, disjoint_from_ext4_journal,
    normalize_table, qualify_ext4_journal, physical_ext4_witness,
)


def audit_case(folder, mode):
    fault = mode == "fault"
    armed = load(folder / "armed.json")
    need(set(armed) == {
        "mode", "identity", "uuid", "path", "pid", "tracer", "db_fd", "journal_fd",
        "db", "journal", "journal_target", "ext4_journal_extents", "linear", "preflush", "active",
    } and armed["mode"] == mode and
         re.fullmatch(r"CHUNKSHIFT-SQLITE-EXT4J-EIO-[0-9a-f]{32}", armed["uuid"]) and
         all(type(armed[x]) is int and armed[x] > 0 for x in ("pid", "tracer", "db_fd", "journal_fd")) and
         armed["pid"] != armed["tracer"] and armed["db_fd"] != armed["journal_fd"],
         "armed identity")
    path = Path(armed["path"])
    need(path.is_absolute() and path.name == "resource.db" and path.parent.name == "private" and
         path.parent.parent.name == "mount" and path.parent.parent.parent.name.startswith("chunkshift-sqlite-eio-ext4j-"),
         "fixture path")
    inode(armed["db"])
    inode(armed["journal"])
    need(armed["db"]["device"] == armed["journal"]["device"] and armed["db"]["inode"] != armed["journal"]["inode"],
         "separate file identity")
    extents = ext4_journal_extents(
        (folder / "superblock.txt").read_text(encoding="utf-8"),
        (folder / "ext4-journal-inode.txt").read_text(encoding="utf-8"),
    )
    need([list(x) for x in extents] == armed["ext4_journal_extents"], "ext4 journal extents mismatch")
    jtarget = armed["journal_target"]
    for phase in ("parked", "armed"):
        need(extent((folder / (phase + "-journal.fiemap")).read_bytes()) == jtarget, "journal extent drift")
    disjoint_from_ext4_journal([jtarget], extents)
    linear = f"0 {SECTORS} linear {armed['identity']} 0"
    fault_norm = normalize_table(ext4_journal_table(armed["identity"], extents))
    need(armed["linear"] == armed["preflush"] == linear and
         armed["active"] == (fault_norm if fault else linear), "preflush/selected mapping")
    need(load(folder / "restored.json") == dict(table=linear, unmounted=True) and
         load(folder / "cleanup.json") == dict(unmounted=True, mapper_removed=True, loop_detached=True), "cleanup")
    status = (folder / "tracee.status").read_text()
    need(any(l.split() == ["TracerPid:", str(armed["tracer"])] for l in status.splitlines()) and
         any(l.split() == ["Pid:", str(armed["pid"])] for l in status.splitlines()), "tracee binding")
    for label in ("initial", "active", "preflush", "armed"):
        mount_evidence((folder / (label + "-mount-options.txt")).read_text(),
                       (folder / (label + "-effective-options.txt")).read_text())
    before, after = prediction()
    original = (folder / "before.db").read_bytes()
    need(len(original) == armed["db"]["size"] and inspect(folder / "before.db") == before, "initial DB snapshot")
    journal = (folder / "parked-journal.bin").read_bytes()
    need(len(journal) == armed["journal"]["size"], "journal inode size")
    parked_records(journal, original)
    maps = [db_offsets((folder / (phase + "-db.fiemap")).read_bytes(), len(original))
            for phase in ("initial", "parked", "armed", "final")]
    need(all(m == maps[0] for m in maps) and jtarget not in maps[0], "DB map drift/overlap")
    disjoint_from_ext4_journal(maps[0], extents)
    initial_img = (folder / "initial.img").read_bytes()
    need(extract_db(initial_img, maps[0]) == original, "initial full physical DB")
    before_ext4j = (folder / "ext4-journal-before.bin").read_bytes()
    need(before_ext4j == ext4_journal_bytes(initial_img, extents) and before_ext4j[:4] == JBD2_MAGIC,
         "initial ext4 journal dump")
    final = load(folder / "final.json")
    need(set(final) == {"db", "journal", "unmount_options"} and final["db"] == armed["db"] and
         type(final["unmount_options"]) is list and
         (("ro" in final["unmount_options"]) != ("rw" in final["unmount_options"])), "final identity/unmount")
    need(("ro" in final["unmount_options"]) if fault else ("rw" in final["unmount_options"]),
         "unexpected final mount mode")
    if final["journal"] is not None:
        inode(final["journal"])
        need(final["journal"]["device"] == armed["journal"]["device"] and
             final["journal"]["inode"] == armed["journal"]["inode"], "final journal inode")
    updated = None
    if not fault:
        updated = (folder / "after.db").read_bytes()
        need(inspect(folder / "after.db") == after and final["journal"] is None, "positive snapshot")
    else:
        need(not (folder / "after.db").exists() and final["journal"] is not None, "fault snapshot/journal")
    raw = (folder / "syscalls.txt").read_text(encoding="ascii")
    park = (folder / "parked.trace").read_text(encoding="ascii")
    events = trace_events(park, str(path.parent), mode, True)
    need(next(e[2] for e in events if e[:2] == ["open", "db"]) == armed["db_fd"] and
         next(e[2] for e in events if e[:2] == ["open", "journal"]) == armed["journal_fd"], "armed FD binding")
    witness = qualify_ext4_journal(raw, park, str(path.parent), mode, journal, original)
    unmounted_img = (folder / "unmounted.img").read_bytes()
    physical = physical_ext4_witness(unmounted_img, maps[0], extents, original, updated, fault)
    after_ext4j = (folder / "ext4-journal-after.bin").read_bytes()
    need(after_ext4j == ext4_journal_bytes(unmounted_img, extents) and after_ext4j[:4] == JBD2_MAGIC,
         "final ext4 journal dump")
    reply = dict(command=COMMAND, reply=reply_expected(fault))
    phases = PREFIX + ["released"] + ([] if fault else ["after-commit"]) + ["returned"]
    need((folder / "stdout.txt").read_bytes() == b"".join(("CS_MARK:" + p + "\n").encode("ascii") for p in phases)
         + canonical(reply) + b"\n" and (folder / "stderr.txt").read_bytes() == b"", "worker result")
    return dict(
        mode=mode, command=COMMAND, before=before, after=None if fault else after,
        reply=reply["reply"], witness=witness, journal_target=jtarget,
        ext4_journal_extents=[list(x) for x in extents], physical=physical,
        final_journal_present=final["journal"] is not None,
        final_mount_mode="ro" if fault else "rw", cleanup="confirmed", **NONCLAIMS,
    )


def audit(root, head):
    names = {"summary.json", "results.json"}
    common = {
        "armed.json", "restored.json", "cleanup.json", "tracee.status", "before.db",
        "initial-db.fiemap", "parked-db.fiemap", "armed-db.fiemap", "final-db.fiemap",
        "parked-journal.fiemap", "armed-journal.fiemap", "parked-journal.bin",
        "superblock.txt", "ext4-journal-inode.txt", "ext4-journal-before.bin", "ext4-journal-after.bin",
        "initial-mount-options.txt", "initial-effective-options.txt", "active-mount-options.txt",
        "active-effective-options.txt", "preflush-mount-options.txt", "preflush-effective-options.txt",
        "armed-mount-options.txt", "armed-effective-options.txt", "parked.trace", "syscalls.txt",
        "stdout.txt", "stderr.txt", "initial.img", "unmounted.img", "final.json",
    }
    for mode in ("control", "fault"):
        names.update(mode + "/" + n for n in common)
    names.add("control/after.db")
    paths = {p.relative_to(root).as_posix(): p for p in root.rglob("*") if p.is_file() and p.name != "sha256.txt"}
    need(set(paths) == names, "exact artifact population")
    need(all(p.stat().st_size <= SIZE for p in paths.values()), "artifact size cap")
    manifest = "".join(sha256(p.read_bytes()).hexdigest() + "  " + n + "\n" for n, p in sorted(paths.items()))
    need((root / "sha256.txt").read_bytes() == manifest.encode("ascii"), "manifest")
    summary = load(root / "summary.json")
    need(summary["commit"] == head and summary["machine"] in ("x86_64", "aarch64")
         and summary["qualification"] == QUALIFICATION and summary["capacity"] == SIZE and summary["block"] == BLOCK
         and len(summary["sqlite_source_id"]) > 32 and summary["strace"].startswith("strace -- version"), "identity")
    need(all(type(summary[k]) is type(v) and summary[k] == v for k, v in NONCLAIMS.items()), "nonclaims")
    rows = [audit_case(root / m, m) for m in ("control", "fault")]
    need(canonical(load(root / "results.json")) == canonical(rows), "replay")
    print("Preflushed SQLite ext4 journal barrier EIO: paired publication PASS; no recovery/durability claim")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--output", required=True, type=Path)
    p.add_argument("--head", required=True)
    a = p.parse_args()
    audit(a.output, a.head)
