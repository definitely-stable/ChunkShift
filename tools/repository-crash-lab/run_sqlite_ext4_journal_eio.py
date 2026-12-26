"""Hosted-only preflushed ext4 internal-journal barrier EIO, no recovery."""
import json
import os
from pathlib import Path
import queue
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import uuid

from dm_error_preflight import owned_loop, owned_mapper, run, table
from run_ext4_read_eio import switch
from run_integrated_fsync_eio import switch_live
from run_directory_eio import mount_rw, observed_unmount
from run_sqlite_db_sync_eio import hosted_root, fiemap, parked_trace, emit, manifest, ROOT
from run_sqlite_journal_sync_eio import identity, db_map, fd_identity, checked_mount

sys.path.insert(0, str(ROOT / "tools/repository-preflight"))
import protected_ref_sqlite as backend
from audit_protected_ref_sqlite import inspect
from sqlite_ext4_journal_eio_oracle import (
    BLOCK, SIZE, SETUP, PREFIX, QUALIFICATION, NONCLAIMS, JBD2_MAGIC, SECTORS,
    need, extent, prediction, db_offsets, extract_db, parked_records,
    ext4_journal_extents, ext4_journal_table, ext4_journal_bytes,
    disjoint_from_ext4_journal, normalize_table,
)

WORKER = Path(__file__).with_name("run_sqlite_db_sync_eio.py").resolve()


def case(root, out, mode):
    fault = mode == "fault"
    folder = out / mode
    folder.mkdir()
    work = Path(tempfile.mkdtemp(prefix="chunkshift-sqlite-eio-ext4j-", dir=root))
    image, point = work / "backing.img", work / "mount"
    point.mkdir()
    path = point / "private" / "resource.db"
    journal = Path(str(path) + "-journal")
    token = "CHUNKSHIFT-SQLITE-EXT4J-EIO-" + uuid.uuid4().hex
    name = token.lower()
    loop = device = None
    loop_attempted = mapper_attempted = created = mount_attempted = mounted = False
    transition = active_fault = False
    before, target_state = prediction()
    try:
        with image.open("xb") as stream:
            stream.truncate(SIZE)
        loop_attempted = True
        loop = run("sudo", "losetup", "--find", "--show", "--nooverlap", image)
        loop_id = owned_loop(loop, image)
        linear = f"0 {SECTORS} linear {loop_id} 0"
        mapper_attempted = True
        run("sudo", "dmsetup", "create", name, "--uuid", token, "--table", linear)
        created = True
        device = owned_mapper(name, token)
        need(int(run("sudo", "blockdev", "--getsize64", device)) == SIZE, "mapper extent")
        table(name, linear)
        run("sudo", "mkfs.ext4", "-F", "-q", "-b", str(BLOCK), "-m", "0", "-J", "size=4",
            "-O", "^fast_commit", "-e", "remount-ro", "-E", "lazy_itable_init=0,lazy_journal_init=0", device)
        mount_attempted = True
        mount_rw(point, device)
        mounted = True
        checked_mount(point, device, name, token, folder, "initial")
        run("sudo", "chown", f"{os.getuid()}:{os.getgid()}", "--", point)
        path.parent.mkdir()
        backend.initialize(path)
        for c in SETUP:
            response = backend.operate(path, c)
            need(response["status"] in ("ACTIVATED", "PREPARED") and response["sqlite_error"] is None, "setup")
        need(inspect(path) == before and not journal.exists(), "initial state")
        original = path.read_bytes()
        (folder / "before.db").write_bytes(original)
        db_id = identity(path, device)
        initial_map = db_map(path, device)
        offsets = db_offsets(initial_map, len(original))
        (folder / "initial-db.fiemap").write_bytes(initial_map)
        need(owned_mapper(name, token) == device and owned_loop(loop, image) == loop_id, "initial ownership")
        observed_unmount(point, device)
        mounted = mount_attempted = False
        initial_img = image.read_bytes()
        need(len(initial_img) == SIZE and extract_db(initial_img, offsets) == original, "initial full physical DB")
        (folder / "initial.img").write_bytes(initial_img)
        header = run("dumpe2fs", "-h", image)
        inode = run("debugfs", "-R", "stat <8>", image)
        (folder / "superblock.txt").write_text(header + "\n", encoding="utf-8")
        (folder / "ext4-journal-inode.txt").write_text(inode + "\n", encoding="utf-8")
        extents = ext4_journal_extents(header, inode)
        disjoint_from_ext4_journal(offsets, extents)
        before_ext4j = ext4_journal_bytes(initial_img, extents)
        need(before_ext4j[:4] == JBD2_MAGIC, "initial jbd2 magic differs")
        (folder / "ext4-journal-before.bin").write_bytes(before_ext4j)
        fault_table = ext4_journal_table(loop_id, extents)
        fault_norm = normalize_table(fault_table)

        mount_attempted = True
        mount_rw(point, device)
        mounted = True
        checked_mount(point, device, name, token, folder, "active")
        need(identity(path, device) == db_id and path.read_bytes() == original and inspect(path) == before
             and db_offsets(db_map(path, device), len(original)) == offsets, "linear remount state")
        args = ["strace", "-ff", "-qq", "-yy", "-s", "256",
                "-e", "trace=%file,close,write,writev,pwrite64,pwritev,pwritev2,fsync,fdatasync,ftruncate,read,readv,pread64,preadv,preadv2,fcntl,dup,dup2,dup3",
                "-o", str(folder / "trace"), sys.executable, "-B", str(WORKER), "--worker", str(path), mode]
        with (folder / "stderr.txt").open("xb") as stderr:
            with subprocess.Popen(args, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=stderr, start_new_session=True, env=dict(os.environ, LC_ALL="C")) as child:
                messages = queue.Queue()

                def read_prefix():
                    try:
                        messages.put(b"".join(child.stdout.readline() for _ in PREFIX))
                    except BaseException as exc:
                        messages.put(exc)

                reader = threading.Thread(target=read_prefix, daemon=True)
                reader.start()
                try:
                    prefix = messages.get(timeout=60)
                    reader.join(timeout=5)
                    need(not reader.is_alive() and child.poll() is None and
                         prefix == b"".join(("CS_MARK:" + p + "\n").encode("ascii") for p in PREFIX), "parked worker")
                    trace, pid, parked = parked_trace(folder, child, str(path.parent), mode)
                    dbfd = next(e[2] for e in parked if e[:2] == ["open", "db"])
                    jfd = next(e[2] for e in parked if e[:2] == ["open", "journal"])
                    need(fd_identity(pid, dbfd, path, device) == db_id, "parked DB identity")
                    journal_id = fd_identity(pid, jfd, journal, device)
                    need(owned_loop(loop, image) == loop_id and owned_mapper(name, token) == device, "preflush ownership")
                    # Identical linear-to-linear normal filesystem-locking
                    # suspend/resume on both lanes materializes delalloc.
                    transition = True
                    preflush = switch_live(point, device, name, token, linear, linear)
                    transition = False
                    need(preflush == linear and child.poll() is None, "preflush table/worker")
                    checked_mount(point, device, name, token, folder, "preflush")
                    need(fd_identity(pid, jfd, journal, device) == journal_id and
                         fd_identity(pid, dbfd, path, device) == db_id, "post-preflush inode identity")
                    payload = journal.read_bytes()
                    need(len(payload) == journal_id["size"], "parked journal size")
                    parked_records(payload, original)
                    (folder / "parked-journal.bin").write_bytes(payload)
                    jb = fiemap(journal, device)
                    jtarget = extent(jb)
                    need(jtarget not in offsets, "rollback journal overlaps DB")
                    disjoint_from_ext4_journal([jtarget], extents)
                    (folder / "parked-journal.fiemap").write_bytes(jb)
                    dbb = db_map(path, device)
                    need(db_offsets(dbb, len(original)) == offsets, "parked DB extent drift")
                    (folder / "parked-db.fiemap").write_bytes(dbb)
                    need(owned_loop(loop, image) == loop_id and owned_mapper(name, token) == device, "fault ownership")
                    table(name, linear)
                    transition = True
                    observed = switch_live(point, device, name, token, linear,
                                           fault_table if fault else linear)
                    transition = False
                    active_fault = fault
                    need(observed == (fault_norm if fault else linear), "active table")
                    checked_mount(point, device, name, token, folder, "armed")
                    armed = fiemap(journal, device)
                    need(extent(armed) == jtarget and child.poll() is None and
                         fd_identity(pid, jfd, journal, device) == journal_id and
                         fd_identity(pid, dbfd, path, device) == db_id, "armed journal identity/extent")
                    (folder / "armed-journal.fiemap").write_bytes(armed)
                    armed_db = db_map(path, device)
                    need(db_offsets(armed_db, len(original)) == offsets, "armed DB extent drift")
                    (folder / "armed-db.fiemap").write_bytes(armed_db)
                    emit(folder / "armed.json", dict(
                        mode=mode, identity=loop_id, uuid=token, path=str(path),
                        pid=pid, tracer=child.pid, db_fd=dbfd, journal_fd=jfd,
                        db=db_id, journal=journal_id, journal_target=jtarget,
                        ext4_journal_extents=[list(x) for x in extents],
                        linear=linear, preflush=preflush, active=observed,
                    ))
                    child.stdin.write(b"continue\n")
                    child.stdin.flush()
                    suffix, _ = child.communicate(timeout=90)
                    (folder / "stdout.txt").write_bytes(prefix + suffix)
                    need(child.returncode == 0 and list(folder.glob("trace.*")) == [trace], "worker exit/trace population")
                finally:
                    if child.poll() is None:
                        os.killpg(child.pid, signal.SIGKILL)
                        child.wait(timeout=30)
                    reader.join(timeout=5)
        trace.rename(folder / "syscalls.txt")
        need((folder / "stderr.txt").read_bytes() == b"", "worker stderr")
        need(identity(path, device) == db_id, "final database inode/size")
        final_map = db_map(path, device)
        need(db_offsets(final_map, len(original)) == offsets, "final DB extent drift")
        (folder / "final-db.fiemap").write_bytes(final_map)
        try:
            final_journal = identity(journal, device)
        except FileNotFoundError:
            final_journal = None
        if not fault:
            need(inspect(path) == target_state and final_journal is None, "positive logical state")
            (folder / "after.db").write_bytes(path.read_bytes())
        else:
            need(final_journal is not None, "fault rollback journal unexpectedly absent")
        need(owned_mapper(name, token) == device and owned_loop(loop, image) == loop_id, "unmount ownership")
        options = observed_unmount(point, device)
        mounted = mount_attempted = False
        need(("ro" in options) != ("rw" in options) and (fault or "rw" in options), "unexpected final mount mode")
        emit(folder / "final.json", dict(db=db_id, journal=final_journal, unmount_options=options))
        need(not os.path.ismount(point) and image.stat().st_size == SIZE, "unmounted image")
        unmounted_img = image.read_bytes()
        (folder / "unmounted.img").write_bytes(unmounted_img)
        after_ext4j = ext4_journal_bytes(unmounted_img, extents)
        (folder / "ext4-journal-after.bin").write_bytes(after_ext4j)
        restored = table(name, observed)
        if active_fault:
            transition = True
            restored = switch(point, name, token, fault_table, linear)
            transition = False
            active_fault = False
        need(restored == linear, "restored linear table")
        emit(folder / "restored.json", dict(table=restored, unmounted=True))
    finally:
        need(not transition, "ambiguous table transition; quarantine fixture")
        need(not mount_attempted or mounted, "ambiguous mount; quarantine fixture")
        if mounted:
            need(owned_mapper(name, token) == device and owned_loop(loop, image) == loop_id, "cleanup ownership")
            observed_unmount(point, device)
        need(not os.path.ismount(point), "mount active")
        if active_fault:
            need(owned_mapper(name, token) == device and owned_loop(loop, image) == loop_id, "restore ownership")
            if not (folder / "unmounted.img").exists():
                need(image.stat().st_size == SIZE, "partial fault image extent")
                shutil.copyfile(image, folder / "unmounted.img")
            switch(point, name, token, fault_table, linear)
        need(not loop_attempted or loop is not None, "ambiguous loop; quarantine")
        need(not mapper_attempted or created, "ambiguous mapper; quarantine")
        if created:
            owned_mapper(name, token)
            need(owned_loop(loop, image) == loop_id, "cleanup loop identity")
            table(name, linear)
            run("sudo", "dmsetup", "remove", name)
        if loop is not None:
            owned_loop(loop, image)
            run("sudo", "losetup", "--detach", loop)
            need(not run("sudo", "losetup", "--associated", image), "loop still associated")
        image.unlink(missing_ok=True)
        point.rmdir()
        work.rmdir()
    emit(folder / "cleanup.json", dict(unmounted=True, mapper_removed=True, loop_detached=True))
    from audit_sqlite_ext4_journal_eio import audit_case
    return audit_case(folder, mode)


def main():
    root = hosted_root()
    need(not run("git", "-C", ROOT, "status", "--porcelain") and
         all(shutil.which(x) for x in ("strace", "mkfs.ext4", "dumpe2fs", "debugfs", "findmnt", "dmsetup", "losetup", "blockdev")),
         "entry capabilities")
    out = root / "repository-sqlite-ext4-journal-eio"
    out.mkdir()
    try:
        db = sqlite3.connect(":memory:")
        try:
            source = db.execute("SELECT sqlite_source_id()").fetchone()[0]
        finally:
            db.close()
        emit(out / "summary.json", dict(
            commit=run("git", "-C", ROOT, "rev-parse", "HEAD"),
            machine=os.uname().machine, kernel=os.uname().release,
            sqlite=sqlite3.sqlite_version, sqlite_source_id=source,
            python=sys.version.split()[0], strace=run("strace", "-V"),
            qualification=QUALIFICATION, capacity=SIZE, block=BLOCK, **NONCLAIMS,
        ))
        rows = [case(root, out, mode) for mode in ("control", "fault")]
        emit(out / "results.json", rows)
        print(json.dumps(rows, sort_keys=True))
    finally:
        manifest(out)


if __name__ == "__main__":
    need(len(sys.argv) == 1, "invalid runner arguments")
    main()
