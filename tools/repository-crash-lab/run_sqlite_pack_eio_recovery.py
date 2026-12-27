"""Hosted-only SQLite + real .NET immutable Pack publication EIO and clone recovery runner."""
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import queue
import shutil
import signal
import sqlite3
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import uuid

from dm_error_preflight import owned_loop, owned_mapper, run, table
from ext4_read_eio_oracle import FIEMAP, error_table
from run_ext4_read_eio import switch, unmount
from run_integrated_fsync_eio import switch_live
from run_directory_eio import mount_rw, observed_unmount
from run_sqlite_db_sync_eio import hosted_root, emit, manifest, physical, fiemap, ROOT
from run_sqlite_journal_sync_eio import checked_mount
from integrated_crash_oracle import fixture_witness
from run import LAB, DLL, invoke

sys.path.insert(0, str(ROOT / "tools/repository-preflight"))
import protected_ref_sqlite as backend
from audit_protected_ref_sqlite import inspect
from sqlite_db_sync_eio_oracle import BLOCK, SIZE, CONFIG, extent, tables
from sqlite_pack_publication_oracle import (
    SUITES, PACK_NAME, PACK_BYTES,
    ACTIVATE_A, PREPARE_GA, PUBLISH_OPA, RECONCILE_EXACT, RECONCILE_CHANGED,
    CONFIG_RO, expected_pub_states, verify_meta, verify_inspection, verify_build_complete,
)
from sqlite_pack_eio_recovery_oracle import (
    QUALIFICATION, LANES, WORKER_MODES, PARK_MARKS, FIEMAP_EXTENTS, FIEMAP_BUF_BYTES,
    NONCLAIMS, canonical, need, phases, expected_reconcile_reply,
    parse_multi_fiemap, assert_disjoint_from_block, verify_remount_record,
    verify_fdinfo, verify_contender, parse_eio_trace, qualify_eio_trace,
)

HERE = Path(__file__).resolve()
STRACE_EVENTS = (
    "%file,close,write,writev,pwrite64,pwritev,pwritev2,"
    "fsync,fdatasync,ftruncate,read,readv,pread64,preadv,preadv2,"
    "fcntl,flock,dup,dup2,dup3,close_range,unshare"
)


def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


def mark(phase):
    data = ("CS_MARK:" + phase + "\n").encode("ascii")
    need(os.write(1, data) == len(data), "marker write")


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def multi_fiemap(path, device):
    st = path.stat()
    need(st.st_dev == device.stat().st_rdev, "multi-fiemap device identity")
    buf = bytearray(FIEMAP_BUF_BYTES)
    struct.pack_into("<QQIIII", buf, 0, 0, max(st.st_size, BLOCK), 0, 0, FIEMAP_EXTENTS, 0)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(fd)
        need(stat.S_ISREG(info.st_mode) and info.st_dev == device.stat().st_rdev, "multi-fiemap fd identity")
        fcntl.ioctl(fd, FIEMAP, buf, True)
    finally:
        os.close(fd)
    return bytes(buf), parse_multi_fiemap(bytes(buf), st.st_size)


def _validate_owned_db(db_path):
    root = hosted_root()
    need(db_path == db_path.resolve(strict=True) and db_path.name == "resource.db" and
         db_path.parent.name == "private" and db_path.parent.parent.name == "mount" and
         db_path.parent.parent.parent.name.startswith("chunkshift-sqlite-packeio-") and
         db_path.parent.parent.parent.parent == root and os.path.ismount(db_path.parent.parent) and
         stat.S_ISREG(db_path.stat().st_mode), "worker db outside owned fixture")
    return db_path.parent


def _validate_contend_dir(case_dir):
    root = hosted_root()
    need(case_dir == case_dir.resolve(strict=True) and case_dir.name == "private" and
         case_dir.parent.name == "mount" and
         case_dir.parent.parent.name.startswith("chunkshift-sqlite-packeio-") and
         case_dir.parent.parent.parent == root and os.path.ismount(case_dir.parent) and
         stat.S_ISDIR(case_dir.stat().st_mode), "contend dir outside owned fixture")


def _dotnet_inspect(source_pack, pack_file, inspect_out):
    p = subprocess.run(["dotnet", str(DLL), "integrated-inspect", str(source_pack), str(pack_file)],
                       cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=120, check=False)
    need(p.returncode == 0 and not p.stderr, f"integrated-inspect failed: {p.stderr}")
    row = json.loads(p.stdout)
    emit(inspect_out, row)
    return row


def contend(case_dir, mode):
    need(mode in ("ex", "sh"), "contender mode")
    _validate_contend_dir(case_dir)
    op = (fcntl.LOCK_EX if mode == "ex" else fcntl.LOCK_SH) | fcntl.LOCK_NB
    fd = os.open(case_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        try:
            fcntl.flock(fd, op)
            acquired, err = True, 0
        except OSError as exc:
            if exc.errno not in (errno.EAGAIN, errno.EWOULDBLOCK):
                raise
            acquired, err = False, 11
    finally:
        os.close(fd)
    row = dict(mode=mode, acquired=acquired, errno=err, opened_db=False,
               directory=str(case_dir), pid=os.getpid())
    sys.stdout.buffer.write(canonical(row) + b"\n")


def run_contender(case_dir, mode, out_path, expected_acquired):
    p = subprocess.run([sys.executable, "-B", str(HERE), "--contend", str(case_dir), mode],
                       cwd=ROOT, capture_output=True, timeout=30, env=dict(os.environ, LC_ALL="C"))
    need(p.returncode == 0 and not p.stderr and p.stdout.endswith(b"\n"), "contender failed")
    row = json.loads(p.stdout[:-1])
    verify_contender(row, mode, expected_acquired)
    emit(out_path, row)
    return row


def worker(db_path, mode, source_pack, inspect_out):
    need(mode in WORKER_MODES, "worker mode")
    case_dir = _validate_owned_db(db_path)
    point = case_dir.parent
    objects_dir = case_dir / "objects"
    meta_path = objects_dir / "gA.meta.json"

    if mode in ("reconcile-exact", "reconcile-changed"):
        need(bool(os.statvfs(point).f_flag & os.ST_RDONLY), "reconcile expects RO mount")
        mark("entry")
        cmd = RECONCILE_EXACT if mode == "reconcile-exact" else RECONCILE_CHANGED
        reply = backend.operate(db_path, cmd)
        mark("returned")
        sys.stdout.buffer.write(canonical(dict(mode=mode, reply=reply)) + b"\n")
        return

    if mode == "engine-recover":
        need(not bool(os.statvfs(point).f_flag & os.ST_RDONLY), "engine-recover expects RW mount")
        need(Path(str(db_path) + "-journal").is_file(), "engine-recover expects hot journal")
        mark("lease-open")
        dir_fd = os.open(case_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            fcntl.flock(dir_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            mark("lease-acquired")
            mark("recover-entry")
            db, cfg = backend.connect(db_path, readonly=False)
            try:
                count = db.execute("SELECT COUNT(*) FROM operations").fetchone()[0]
                need(count == 0 and db.execute("PRAGMA integrity_check").fetchall() == [("ok",)] and
                     db.execute("PRAGMA foreign_key_check").fetchall() == [], "recovered SQL state")
                reply = dict(kind="ENGINE_REOPEN", operations=count, config=cfg)
            finally:
                db.close()
            mark("recover-returned")
        finally:
            os.close(dir_fd)
        mark("lease-released")
        sys.stdout.buffer.write(canonical(dict(mode=mode, reply=reply)) + b"\n")
        return

    def hook(phase):
        mark(phase)
        if mode in ("publish-control", "publish-fault") and phase == "before-commit":
            need(sys.stdin.buffer.readline() == b"continue\n", "release protocol")
            mark("released")

    mark("lease-open")
    dir_fd = os.open(case_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        op = (fcntl.LOCK_SH if mode == "pinned-read" else fcntl.LOCK_EX) | fcntl.LOCK_NB
        fcntl.flock(dir_fd, op)
        mark("lease-acquired")
        if mode == "pinned-read":
            mark("read-entry")
            db, _ = backend.connect(db_path, readonly=True)
            try:
                active_ref, revision, owner, epoch = db.execute(
                    "SELECT ref,revision,owner,epoch FROM resource WHERE singleton=1").fetchone()
            finally:
                db.close()
            need(active_ref == "gA" and revision == 1, "active ref mismatch")
            meta = json.loads(meta_path.read_bytes())
            insp = _dotnet_inspect(source_pack, objects_dir / meta["pack_file"], inspect_out)
            need(insp["accepted"] is True and insp["sha256"] == meta["pack_digest"] and
                 insp["expected_sha256"] == meta["pack_digest"], "pinned-read pack mismatch")
            mark("pack-verified")
            mark("read-returned")
            reply = dict(status="PINNED_OK", ref=active_ref, revision=revision,
                         owner=owner, epoch=epoch, pack_digest=insp["sha256"])
        else:
            meta = json.loads(meta_path.read_bytes())
            insp = _dotnet_inspect(source_pack, objects_dir / meta["pack_file"], inspect_out)
            need(insp["accepted"] is True and insp["sha256"] == meta["pack_digest"] and
                 insp["expected_sha256"] == meta["pack_digest"], "staged pack verification failed")
            mark("pack-verified")
            mark("publish-entry")
            reply = backend.operate(db_path, PUBLISH_OPA, hook)
            mark("publish-returned")
    finally:
        os.close(dir_fd)
    mark("lease-released")
    sys.stdout.buffer.write(canonical(dict(mode=mode, reply=reply)) + b"\n")


def leased_admin(case_dir, db_path, cmd):
    fd = os.open(case_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return backend.operate(db_path, cmd)
    finally:
        os.close(fd)


def stage_pack(objects_dir, source_pack, fixture, suite, out_folder):
    objects_dir.mkdir(mode=0o700)
    pack_path = objects_dir / PACK_NAME
    built = invoke(["integrated-build", source_pack, objects_dir, "none"], out_folder, "build-pack")
    verify_build_complete(built, fixture["sha256"])
    need(pack_path.is_file() and pack_path.stat().st_size == PACK_BYTES, "staged pack size")
    meta = dict(
        candidate="gA", suite=suite, pack_file=PACK_NAME,
        pack_id=fixture["pack_id"], pack_digest=fixture["sha256"],
        bytes=PACK_BYTES, frames=fixture["frames"],
    )
    verify_meta(meta, suite, fixture["sha256"], fixture["pack_id"])
    meta_path = objects_dir / "gA.meta.json"
    with meta_path.open("xb") as stream:
        stream.write(canonical(meta) + b"\n")
        stream.flush()
        os.fsync(stream.fileno())
    sync_dir(objects_dir)
    emit(out_folder / "gA.meta.json", meta)
    return meta, pack_path, meta_path


def _find_traced_worker_pid(strace_pid, db_path, mode):
    limit = time.monotonic() + 10
    while time.monotonic() < limit:
        children_path = Path(f"/proc/{strace_pid}/task/{strace_pid}/children")
        try:
            pids = [int(x) for x in children_path.read_text(encoding="ascii").split()]
        except FileNotFoundError:
            pids = []
        matched = []
        for pid in pids:
            try:
                status_text = Path(f"/proc/{pid}/status").read_text(encoding="ascii")
                cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
            except FileNotFoundError:
                continue
            if (f"TracerPid:\t{strace_pid}" in status_text and
                    b"--worker" in cmdline and str(db_path).encode("utf-8") in cmdline and
                    mode.encode("ascii") in cmdline):
                matched.append((pid, status_text))
        if len(matched) == 1:
            return matched[0]
        time.sleep(0.05)
    raise AssertionError(f"timed out finding traced worker PID for {mode}")


def _wait_parked_trace(trace_path, directory, mode):
    limit = time.monotonic() + 10
    while time.monotonic() < limit:
        if trace_path.exists():
            raw = trace_path.read_text(encoding="ascii")
            try:
                events = parse_eio_trace(raw, directory, mode, partial=True)
                if [e[1] for e in events if e[0] == "mark"] == PARK_MARKS:
                    return raw, events
            except AssertionError:
                pass
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for parked trace: {mode}")


def _fd_exclusive_obs(pid, fd, path, evidence, label):
    proc = Path(f"/proc/{pid}/fd")
    st = os.stat(proc / str(fd))
    p_st = path.stat()
    need((st.st_dev, st.st_ino) == (p_st.st_dev, p_st.st_ino), "fd identity differs")
    need(os.readlink(proc / str(fd)) == str(path), "fd name differs")
    info = Path(f"/proc/{pid}/fdinfo/{fd}").read_text(encoding="utf-8")
    (evidence / (label + "-fdinfo.txt")).write_text(info, encoding="utf-8")
    verify_fdinfo(info)


def run_normal_worker(folder, db_path, mode, source_pack, fixture, expected_reply, expected_marks, *, hot=False):
    folder.mkdir()
    inspect_out = folder / "inspect.json"
    trace_path = folder / "syscalls.txt"
    cmd = ["strace", "-qq", "-yy", "-s", "256", "-e", "trace=" + STRACE_EVENTS,
           "-o", str(trace_path), sys.executable, "-B", str(HERE), "--worker",
           str(db_path), mode, str(source_pack), str(inspect_out)]
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, timeout=180, env=dict(os.environ, LC_ALL="C"))
    (folder / "stdout.txt").write_bytes(p.stdout)
    (folder / "stderr.txt").write_bytes(p.stderr)
    need(p.returncode == 0 and not p.stderr, f"{mode} worker failed: {p.stderr.decode(errors='replace')}")
    exp_stdout = (b"".join(("CS_MARK:" + m + "\n").encode("ascii") for m in expected_marks) +
                  canonical(dict(mode=mode, reply=expected_reply)) + b"\n")
    need(p.stdout == exp_stdout, f"{mode} stdout mismatch: {p.stdout!r}")
    if mode == "pinned-read":
        verify_inspection(json.loads(inspect_out.read_bytes()), True, fixture["sha256"], fixture["sha256"])
    events = parse_eio_trace(trace_path.read_text(encoding="ascii"), str(db_path.parent), mode)
    return qualify_eio_trace(events, mode, hot=hot)


def observe_remount(point, loop, image, identity, phase):
    device = Path(loop)
    need(owned_loop(loop, image) == identity and os.path.ismount(point) and
         point.stat().st_dev == device.stat().st_rdev, "owned mounted loop")
    raw = json.loads(run("findmnt", "-J", "--mountpoint", point, "-o", "SOURCE,FSTYPE,OPTIONS,TARGET"))
    fs = raw["filesystems"]
    need(len(fs) == 1 and fs[0]["target"] == str(point) and fs[0]["source"] == loop, "mount source")
    row = dict(
        mode="rw" if phase == "engine-rw" else "ro", loop=loop, loop_identity=identity,
        backing=str(image), mountpoint=str(point), device=device.stat().st_rdev,
        root_device=point.stat().st_dev, source=fs[0]["source"], fstype=fs[0]["fstype"],
        options=fs[0]["options"], effective=(Path("/proc/fs/ext4") / device.name / "options").read_text(),
        block_ro=int(run("sudo", "blockdev", "--getro", loop)),
        statvfs_ro=bool(os.statvfs(point).f_flag & os.ST_RDONLY),
        capacity=int(run("sudo", "blockdev", "--getsize64", loop)),
    )
    verify_remount_record(row, phase)
    return row


def remount_phase(work, out, lane, phase, source_pack, fixture, before_img, before_db, meta_bytes):
    image, point = work / "clone.img", work / "mount"
    folder = out / phase
    folder.mkdir()
    need(not os.path.ismount(point) and not list(point.iterdir()) and
         image.is_file() and not image.is_symlink() and image.stat().st_nlink == 1 and
         image.read_bytes() == before_img and not run("sudo", "losetup", "--associated", image),
         "unmounted unattached clone admission")
    ro = phase != "engine-rw"
    loop = identity = None
    loop_attempted = mount_attempted = mounted = False
    try:
        loop_attempted = True
        args = ["sudo", "losetup", "--find", "--show", "--nooverlap"]
        if ro:
            args.append("--read-only")
        loop = run(*args, image)
        identity = owned_loop(loop, image)
        need(int(run("sudo", "blockdev", "--getro", loop)) == int(ro), "loop ro state")
        options = "ro,noload,nodev,nosuid,noexec,noatime" if ro else (
            "rw,nodev,nosuid,noexec,noatime,errors=remount-ro,commit=600")
        mount_attempted = True
        run("sudo", "mount", "-t", "ext4", "-o", options, loop, point)
        mounted = True
        m_row = observe_remount(point, loop, image, identity, phase)
        emit(folder / "mount.json", m_row)
        db_path = point / "private" / "resource.db"
        journal_path = Path(str(db_path) + "-journal")
        pack_path = point / "private" / "objects" / PACK_NAME
        meta_path = point / "private" / "objects" / "gA.meta.json"
        need(pack_path.read_bytes() == source_pack.read_bytes() and
             meta_path.read_bytes() == meta_bytes, "mounted pack/meta drift")

        result = {}
        if ro:
            hot = lane == "fault" and phase == "initial-ro"
            need(journal_path.is_file() == hot, f"journal presence mismatch in {phase}")
            for binding in ("exact", "changed"):
                rep = expected_reconcile_reply(lane, phase, binding)
                w = run_normal_worker(
                    folder / f"reconcile-{binding}", db_path, f"reconcile-{binding}",
                    source_pack, fixture, rep, ["entry", "returned"], hot=hot,
                )
                result[f"reconcile_{binding}"] = dict(reply=rep, witness=w)
            insp = _dotnet_inspect(source_pack, pack_path, folder / "pack-inspect.json")
            verify_inspection(insp, True, fixture["sha256"], fixture["sha256"])
            result["pack_verified"] = True
        else:
            need(journal_path.is_file(), "engine-rw expects hot journal")
            w = run_normal_worker(
                folder / "engine-recover", db_path, "engine-recover",
                source_pack, fixture,
                dict(kind="ENGINE_REOPEN", operations=0, config=CONFIG),
                ["lease-open", "lease-acquired", "recover-entry", "recover-returned", "lease-released"],
            )
            need(not journal_path.exists() and db_path.read_bytes() == before_db and
                 inspect(db_path) == expected_pub_states()["after_setup"], "recovered DB mismatch")
            need(pack_path.read_bytes() == source_pack.read_bytes() and
                 meta_path.read_bytes() == meta_bytes, "engine-rw mutated pack/meta")
            insp = _dotnet_inspect(source_pack, pack_path, folder / "pack-inspect.json")
            verify_inspection(insp, True, fixture["sha256"], fixture["sha256"])
            result["recover_witness"] = w
            result["pack_verified"] = True

        final_m = observe_remount(point, loop, image, identity, phase)
        need(final_m == m_row, "mount policy changed")
        emit(folder / "pre-unmount.json", final_m)
        unmount(point, Path(loop), ro)
        mounted = mount_attempted = False
    finally:
        need(not mount_attempted or mounted, "ambiguous mount; retain clone")
        if mounted:
            need(identity is not None and owned_loop(loop, image) == identity, "cleanup ownership")
            unmount(point, Path(loop), ro)
        need(not os.path.ismount(point), "mount active")
        need(not loop_attempted or (loop is not None and identity is not None), "ambiguous loop")
        if loop is not None:
            need(owned_loop(loop, image) == identity, "cleanup loop ownership")
            run("sudo", "losetup", "--detach", loop)
            need(not run("sudo", "losetup", "--associated", image), "loop still associated")
        if image.is_file():
            shutil.copyfile(image, folder / "unmounted.img")
    after_img = (folder / "unmounted.img").read_bytes()
    if ro:
        need(after_img == before_img, f"RO phase {phase} mutated image")
    else:
        need(after_img != before_img, "engine-rw image unchanged")
    emit(folder / "result.json", dict(
        phase=phase, before_sha256=sha256_hex(before_img), after_sha256=sha256_hex(after_img), **result,
    ))
    return after_img, dict(phase=phase, before_sha256=sha256_hex(before_img),
                           after_sha256=sha256_hex(after_img), **result)


def run_case(root, out, suite, lane, source_pack, fixture):
    fault = lane == "fault"
    states = expected_pub_states()
    folder = out / suite / lane
    folder.mkdir(parents=True)
    work = Path(tempfile.mkdtemp(prefix="chunkshift-sqlite-packeio-", dir=root))
    image, point = work / "backing.img", work / "mount"
    point.mkdir()
    case_dir = point / "private"
    db_path = case_dir / "resource.db"
    token = "CHUNKSHIFT-SQLITE-PACKEIO-" + uuid.uuid4().hex
    name = token.lower()
    loop = device = None
    loop_attempted = mapper_attempted = created = mount_attempted = mounted = False
    transition = active_fault = False
    try:
        with image.open("xb") as stream:
            stream.truncate(SIZE)
        loop_attempted = True
        loop = run("sudo", "losetup", "--find", "--show", "--nooverlap", image)
        loop_id = owned_loop(loop, image)
        linear = f"0 {SIZE // 512} linear {loop_id} 0"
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
        case_dir.mkdir(mode=0o700)
        backend.initialize(db_path)
        need(leased_admin(case_dir, db_path, ACTIVATE_A)["status"] == "ACTIVATED", "activate A")
        meta, pack_path, meta_path = stage_pack(case_dir / "objects", source_pack, fixture, suite, folder)
        meta_bytes = meta_path.read_bytes()
        need(leased_admin(case_dir, db_path, PREPARE_GA)["status"] == "PREPARED", "prepare gA")
        need(inspect(db_path) == states["after_setup"] and not Path(str(db_path) + "-journal").exists(),
             "initial SQL state")
        before_db = db_path.read_bytes()
        (folder / "before.db").write_bytes(before_db)

        db_buf = fiemap(db_path, device)
        target = extent(db_buf)
        (folder / "initial.fiemap").write_bytes(db_buf)
        pack_buf, pack_ranges = multi_fiemap(pack_path, device)
        meta_buf, meta_ranges = multi_fiemap(meta_path, device)
        assert_disjoint_from_block(target, pack_ranges, "pack")
        assert_disjoint_from_block(target, meta_ranges, "meta")
        (folder / "pack.fiemap").write_bytes(pack_buf)
        (folder / "meta.fiemap").write_bytes(meta_buf)
        emit(folder / "disjointness.json", dict(target=target, pack_ranges=pack_ranges, meta_ranges=meta_ranges))

        linear, failed_table = tables(loop_id, target)
        observed_unmount(point, device)
        mounted = mount_attempted = False
        need(physical(image, target) == before_db[:BLOCK], "initial physical page 0 mismatch")

        mount_attempted = True
        mount_rw(point, device)
        mounted = True
        checked_mount(point, device, name, token, folder, "active")
        need(db_path.read_bytes() == before_db and extent(fiemap(db_path, device)) == target,
             "remount fixture differs")

        wfolder = folder / "worker"
        wfolder.mkdir()
        inspect_out = wfolder / "inspect.json"
        trace_path = wfolder / "syscalls.txt"
        mode = "publish-fault" if fault else "publish-control"
        cmd = ["strace", "-qq", "-yy", "-s", "256", "-e", "trace=" + STRACE_EVENTS,
               "-o", str(trace_path), sys.executable, "-B", str(HERE), "--worker",
               str(db_path), mode, str(source_pack), str(inspect_out)]
        expected_prefix = b"".join(("CS_MARK:" + p + "\n").encode("ascii") for p in PARK_MARKS)
        with (wfolder / "stderr.txt").open("xb") as stderr:
            with subprocess.Popen(cmd, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=stderr, start_new_session=True, env=dict(os.environ, LC_ALL="C")) as child:
                messages = queue.Queue()

                def read_prefix():
                    try:
                        messages.put(b"".join(child.stdout.readline() for _ in PARK_MARKS))
                    except BaseException as exc:
                        messages.put(exc)

                reader = threading.Thread(target=read_prefix, daemon=True)
                reader.start()
                try:
                    prefix = messages.get(timeout=120)
                    reader.join(timeout=5)
                    need(not isinstance(prefix, BaseException) and not reader.is_alive() and
                         child.poll() is None and prefix == expected_prefix,
                         f"{mode} parked mismatch: {prefix!r}")
                    worker_pid, status_text = _find_traced_worker_pid(child.pid, db_path, mode)
                    parked_raw, parked_events = _wait_parked_trace(trace_path, str(case_dir), mode)
                    (wfolder / "parked.trace").write_text(parked_raw, encoding="ascii")
                    (wfolder / "tracee.status").write_text(status_text, encoding="ascii")
                    flocks = [e for e in parked_events if e[0] == "flock"]
                    need(len(flocks) == 1 and flocks[0][2] == "LOCK_EX|LOCK_NB" and flocks[0][3] == 0,
                         "parked flock")
                    _fd_exclusive_obs(worker_pid, flocks[0][1], case_dir, wfolder, "parked")
                    ex_d = run_contender(case_dir, "ex", wfolder / "contend-ex-during.json", False)
                    sh_d = run_contender(case_dir, "sh", wfolder / "contend-sh-during.json", False)
                    parked_fiemap = fiemap(db_path, device)
                    need(extent(parked_fiemap) == target, "parked extent drift")
                    (folder / "parked.fiemap").write_bytes(parked_fiemap)
                    observed = table(name, linear)
                    if fault:
                        transition = True
                        observed = switch_live(point, device, name, token, linear, error_table(loop_id, target))
                        transition = False
                        active_fault = True
                    armed_fiemap = fiemap(db_path, device)
                    need(extent(armed_fiemap) == target and child.poll() is None, "armed extent/worker")
                    (folder / "armed.fiemap").write_bytes(armed_fiemap)
                    need(observed == (failed_table if fault else linear), "active table mismatch")
                    emit(folder / "armed.json", dict(mode=mode, identity=loop_id, uuid=token,
                         target=target, linear=linear, active=observed, pid=worker_pid))
                    child.stdin.write(b"continue\n")
                    child.stdin.flush()
                    suffix, _ = child.communicate(timeout=90)
                    (wfolder / "stdout.txt").write_bytes(prefix + suffix)
                    need(child.returncode == 0, f"{mode} exit rc={child.returncode}")
                finally:
                    if child.poll() is None:
                        os.killpg(child.pid, signal.SIGKILL)
                        child.wait(timeout=30)
                    reader.join(timeout=5)
        need((wfolder / "stderr.txt").read_bytes() == b"", f"{mode} stderr")
        verify_inspection(json.loads(inspect_out.read_bytes()), True, fixture["sha256"], fixture["sha256"])
        raw_t = trace_path.read_text(encoding="ascii")
        need(raw_t.startswith(parked_raw), "parked prefix drift")
        w_events = parse_eio_trace(raw_t, str(case_dir), mode)
        w_witness = qualify_eio_trace(w_events, mode, parked=parked_events)
        exp_reply = dict(
            status="UNKNOWN" if fault else "MODEL_COMMITTED",
            sqlite_error="SQLITE_IOERR_FSYNC" if fault else None,
            error_stage="commit" if fault else None,
            config=CONFIG,
        )
        exp_marks = PARK_MARKS + ["released"] + ([] if fault else ["after-commit"]) + ["publish-returned", "lease-released"]
        exp_stdout = (b"".join(("CS_MARK:" + m + "\n").encode("ascii") for m in exp_marks) +
                      canonical(dict(mode=mode, reply=exp_reply)) + b"\n")
        need((wfolder / "stdout.txt").read_bytes() == exp_stdout, f"{mode} stdout mismatch")

        ex_after = run_contender(case_dir, "ex", folder / "contend-ex-after.json", True)
        pinned_w = None
        if not fault:
            need(inspect(db_path) == states["after_publish"] and not Path(str(db_path) + "-journal").exists(),
                 "control post-commit SQL mismatch")
            (folder / "after.db").write_bytes(db_path.read_bytes())
            pinned_w = run_normal_worker(
                folder / "pinned-read", db_path, "pinned-read", source_pack, fixture,
                dict(status="PINNED_OK", ref="gA", revision=1, owner="A", epoch=1, pack_digest=fixture["sha256"]),
                ["lease-open", "lease-acquired", "read-entry", "pack-verified", "read-returned", "lease-released"],
            )
        else:
            need(Path(str(db_path) + "-journal").is_file(), "fault missing hot journal")

        observed_unmount(point, device)
        mounted = mount_attempted = False
        shutil.copyfile(image, folder / "unmounted.img")
        if active_fault:
            transition = True
            restored = switch(point, name, token, failed_table, linear)
            transition = False
            active_fault = False
            need(restored == linear, "restored linear table")
    finally:
        need(not transition, "ambiguous table transition; quarantine")
        need(not mount_attempted or mounted, "ambiguous mount; quarantine")
        if mounted:
            need(owned_mapper(name, token) == device and owned_loop(loop, image) == loop_id, "cleanup ownership")
            observed_unmount(point, device)
        need(not os.path.ismount(point), "mount active")
        if active_fault:
            need(owned_mapper(name, token) == device and owned_loop(loop, image) == loop_id, "restore ownership")
            if not (folder / "unmounted.img").exists():
                shutil.copyfile(image, folder / "unmounted.img")
            switch(point, name, token, failed_table, linear)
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

    # Isolated clean-image clone remount & recovery (never mount original unmounted.img).
    original = (folder / "unmounted.img").read_bytes()
    rwork = Path(tempfile.mkdtemp(prefix="chunkshift-sqlite-packeio-remount-", dir=root))
    clone_img = rwork / "clone.img"
    rpoint = rwork / "mount"
    rpoint.mkdir()
    with clone_img.open("xb") as stream:
        need(stream.write(original) == len(original), "clone write")
        stream.flush()
        os.fsync(stream.fileno())
    current = original
    phase_rows = []
    for phase in phases(lane):
        current, prow = remount_phase(rwork, folder, lane, phase, source_pack, fixture,
                                      current, before_db, meta_bytes)
        phase_rows.append(prow)
    need((folder / "unmounted.img").read_bytes() == original and not os.path.ismount(rpoint) and
         not run("sudo", "losetup", "--associated", clone_img), "source immutability/cleanup")
    clone_img.unlink()
    rpoint.rmdir()
    rwork.rmdir()
    return dict(suite=suite, lane=lane, worker=w_witness, contend_during=[ex_d, sh_d],
                contend_after=ex_after, pinned_read=pinned_w,
                unmounted_sha256=sha256_hex(original), phases=phase_rows)


def main():
    root = hosted_root()
    need(not run("git", "-C", ROOT, "status", "--porcelain") and
         all(shutil.which(x) for x in ("dotnet", "strace", "mkfs.ext4", "findmnt", "dmsetup", "losetup", "blockdev")),
         "entry capabilities")
    out = root / "repository-sqlite-pack-eio-recovery"
    out.mkdir()
    try:
        with (out / "build.log").open("x", encoding="utf-8") as log:
            subprocess.run(["dotnet", "build", str(LAB / "ChunkShift.Repository.CrashLab.csproj"),
                            "-c", "Release", "--disable-build-servers"],
                           cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True)
        fixtures = {}
        for suite in SUITES:
            sp = out / f"{suite}-source.pack"
            fx = invoke(["integrated-fixture", suite, sp], out, f"{suite}-fixture")
            fixture_witness(sp.read_bytes(), fx, suite)
            fixtures[suite] = (sp, fx)
        db = sqlite3.connect(":memory:")
        try:
            source_id = db.execute("SELECT sqlite_source_id()").fetchone()[0]
        finally:
            db.close()
        emit(out / "summary.json", dict(
            commit=run("git", "-C", ROOT, "rev-parse", "HEAD"),
            machine=os.uname().machine, kernel=os.uname().release,
            sdk=run("dotnet", "--version"), sqlite=sqlite3.sqlite_version,
            sqlite_source_id=source_id, python=sys.version.split()[0],
            strace=run("strace", "-V"), qualification=QUALIFICATION, **NONCLAIMS,
        ))
        rows = []
        for suite in SUITES:
            sp, fx = fixtures[suite]
            for lane in LANES:
                rows.append(run_case(root, out, suite, lane, sp, fx))
        emit(out / "results.json", rows)
    finally:
        manifest(out)
    from audit_sqlite_pack_eio_recovery import audit
    audit(out, json.loads((out / "summary.json").read_bytes())["commit"])


if __name__ == "__main__":
    if len(sys.argv) == 6 and sys.argv[1] == "--worker":
        worker(Path(sys.argv[2]), sys.argv[3], Path(sys.argv[4]), Path(sys.argv[5]))
    elif len(sys.argv) == 4 and sys.argv[1] == "--contend":
        contend(Path(sys.argv[2]), sys.argv[3])
    else:
        need(len(sys.argv) == 1, "invalid runner arguments")
        main()
