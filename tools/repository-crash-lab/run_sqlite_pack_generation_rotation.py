"""Hosted-only SQLite + real .NET immutable Pack generation rotation runner."""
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
import subprocess
import sys
import tempfile
import threading
import time
import uuid

from dm_error_preflight import owned_loop, owned_mapper, run, table
from directory_eio_oracle import BLOCK, SIZE, SECTORS
from run_directory_eio import mount_rw, observed_unmount
from run_sqlite_db_sync_eio import hosted_root, emit, manifest, ROOT
from run_sqlite_journal_sync_eio import checked_mount
from lease_lifetime_cases import enable_subreaper, assert_no_children, fd_observation
from integrated_crash_oracle import fixture_witness
from run import LAB, DLL, invoke

sys.path.insert(0, str(ROOT / "tools/repository-preflight"))
import protected_ref_sqlite as backend
from audit_protected_ref_sqlite import inspect
from sqlite_pack_publication_oracle import (
    SUITES, PACK_NAME, PACK_BYTES,
    ACTIVATE_A, ACTIVATE_B, PREPARE_GA, PUBLISH_OPA,
    verify_inspection, verify_build_complete,
)
from sqlite_pack_generation_rotation_oracle import (
    QUALIFICATION, SCENARIOS, WORKER_MODES, MARKS, NONCLAIMS, PACK_REL,
    PREPARE_GB, PUBLISH_OPB_A, PUBLISH_OPB_B,
    GUARD_CONFLICT, GUARD_REUSE, GUARD_RECONCILE,
    RECONCILE_OPA_A_EXACT, RECONCILE_OPA_A_CHANGED,
    RECONCILE_OPB_A_EXACT, RECONCILE_OPB_A_CHANGED,
    RECONCILE_OPB_B_EXACT, RECONCILE_OPB_B_CHANGED,
    CONFIG, canonical, need, expected_rot_states, verify_gen_meta,
    verify_shared_fdinfo, verify_exclusive_fdinfo, verify_contender,
    parse_rot_trace, qualify_rot_trace,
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


def _validate_worker_db(db_path):
    root = hosted_root()
    need(db_path == db_path.resolve(strict=True) and db_path.name == "resource.db" and
         db_path.parent.parent.name == "mount" and
         db_path.parent.parent.parent.name.startswith("chunkshift-sqlite-packrot-") and
         db_path.parent.parent.parent.parent == root and os.path.ismount(db_path.parent.parent) and
         stat.S_ISREG(db_path.stat().st_mode), "worker db outside owned fixture")
    return db_path.parent


def _validate_contend_dir(case_dir):
    root = hosted_root()
    need(case_dir == case_dir.resolve(strict=True) and case_dir.parent.name == "mount" and
         case_dir.parent.parent.name.startswith("chunkshift-sqlite-packrot-") and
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
    need(p.returncode == 0 and not p.stderr and p.stdout.endswith(b"\n"), "contender process failed")
    row = json.loads(p.stdout[:-1])
    verify_contender(row, mode, expected_acquired)
    emit(out_path, row)
    return row


def worker(db_path, mode, source_pack, inspect_out):
    need(mode in WORKER_MODES, "worker mode")
    case_dir = _validate_worker_db(db_path)
    objects_dir = case_dir / "objects"

    def hook(phase):
        mark(phase)
        if mode == "cut-before-gB-commit" and phase == "before-commit":
            sys.stdin.buffer.readline()

    def verify_gen(candidate):
        meta = json.loads((objects_dir / f"{candidate}.meta.json").read_bytes())
        pack_file = objects_dir / meta["pack_file"]
        insp = _dotnet_inspect(source_pack, pack_file, inspect_out)
        need(insp["accepted"] is True and insp["sha256"] == meta["pack_digest"] and
             insp["expected_sha256"] == meta["pack_digest"], f"{candidate} pack verification failed")
        return meta, insp

    mark("lease-open")
    dir_fd = os.open(case_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        is_reader = mode in ("pinned-read-park", "pinned-read-gB", "pinned-read-gA")
        op = (fcntl.LOCK_SH if is_reader else fcntl.LOCK_EX) | fcntl.LOCK_NB
        try:
            fcntl.flock(dir_fd, op)
        except OSError as exc:
            if mode == "blocked-writer" and exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                mark("lease-busy")
                reply = dict(status="LEASE_BUSY", errno=11, opened_db=False)
                os.close(dir_fd)
                mark("lease-released")
                sys.stdout.buffer.write(canonical(dict(mode=mode, reply=reply)) + b"\n")
                return
            raise
        mark("lease-acquired")

        if is_reader:
            mark("read-entry")
            db, _ = backend.connect(db_path, readonly=True)
            try:
                active_ref, revision, owner, epoch = db.execute(
                    "SELECT ref,revision,owner,epoch FROM resource WHERE singleton=1").fetchone()
            finally:
                db.close()
            exp_gen = "gB" if mode == "pinned-read-gB" else "gA"
            exp_rev = 2 if mode == "pinned-read-gB" else 1
            need(active_ref == exp_gen and revision == exp_rev, f"active ref mismatch: {active_ref}/{revision}")
            _, insp = verify_gen(exp_gen)
            mark("pack-verified")
            if mode == "pinned-read-park":
                mark("pinned-park")
                need(sys.stdin.buffer.readline() == b"continue\n", "pinned release protocol")
                mark("released")
            mark("read-returned")
            reply = dict(status="PINNED_OK", ref=active_ref, revision=revision,
                         owner=owner, epoch=epoch, pack_digest=insp["sha256"])
        else:
            candidate = "gA" if mode == "guard-reuse" else "gB"
            verify_gen(candidate)
            mark("pack-verified")
            if mode == "rotate-gB":
                mark("prepare-entry")
                prep = backend.operate(db_path, PREPARE_GB, hook)
                need(prep["status"] == "PREPARED", f"prepare gB failed: {prep}")
                mark("prepare-returned")
                mark("publish-entry")
                reply = backend.operate(db_path, PUBLISH_OPB_A, hook)
                mark("publish-returned")
            elif mode == "owner-B-rotate":
                mark("prepare-entry")
                prep = backend.operate(db_path, PREPARE_GB, hook)
                need(prep["status"] == "PREPARED", f"prepare gB failed: {prep}")
                mark("prepare-returned")
                mark("publish-entry")
                reply = backend.operate(db_path, PUBLISH_OPB_B, hook)
                mark("publish-returned")
            elif mode in ("stale-A-rotate", "cut-before-gB-commit"):
                mark("publish-entry")
                reply = backend.operate(db_path, PUBLISH_OPB_A, hook)
                mark("publish-returned")
            elif mode == "guard-conflict":
                mark("publish-entry")
                reply = backend.operate(db_path, GUARD_CONFLICT, hook)
                mark("publish-returned")
            elif mode == "guard-reuse":
                mark("publish-entry")
                reply = backend.operate(db_path, GUARD_REUSE, hook)
                mark("publish-returned")
            else:
                mark("publish-entry")
                reply = backend.operate(db_path, GUARD_RECONCILE, hook)
                mark("publish-returned")
    finally:
        if mode != "blocked-writer":
            os.close(dir_fd)
    if mode != "blocked-writer":
        mark("lease-released")
        sys.stdout.buffer.write(canonical(dict(mode=mode, reply=reply)) + b"\n")


def leased_admin(case_dir, db_path, cmd, *, shared=False):
    fd = os.open(case_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        fcntl.flock(fd, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
        return backend.operate(db_path, cmd)
    finally:
        os.close(fd)


def stage_gen(objects_dir, candidate, source_pack, fixture, suite, out_folder):
    objects_dir.mkdir(mode=0o700, exist_ok=True)
    gen_dir = objects_dir / candidate
    gen_dir.mkdir(mode=0o700)
    pack_path = gen_dir / PACK_NAME
    built = invoke(["integrated-build", source_pack, gen_dir, "none"], out_folder, f"build-{candidate}")
    verify_build_complete(built, fixture["sha256"])
    need(pack_path.is_file() and pack_path.stat().st_size == PACK_BYTES, f"staged {candidate} pack size")
    sync_dir(gen_dir)
    meta = dict(
        candidate=candidate, suite=suite, pack_file=PACK_REL[candidate],
        pack_id=fixture["pack_id"], pack_digest=fixture["sha256"],
        bytes=PACK_BYTES, frames=fixture["frames"],
    )
    verify_gen_meta(meta, candidate, suite, fixture["sha256"], fixture["pack_id"])
    meta_path = objects_dir / f"{candidate}.meta.json"
    with meta_path.open("xb") as stream:
        stream.write(canonical(meta) + b"\n")
        stream.flush()
        os.fsync(stream.fileno())
    sync_dir(objects_dir)
    emit(out_folder / f"{candidate}.meta.json", meta)
    return meta, pack_path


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


def _wait_parked_trace(trace_path, directory, mode, exp_marks):
    limit = time.monotonic() + 10
    while time.monotonic() < limit:
        if trace_path.exists():
            raw = trace_path.read_text(encoding="ascii")
            try:
                events = parse_rot_trace(raw, directory, mode, partial=True)
                if [e[1] for e in events if e[0] == "mark"] == exp_marks:
                    return raw, events
            except AssertionError:
                pass
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for parked trace: {mode}")


def run_normal_worker(folder, db_path, mode, source_pack, fixture, expected_reply):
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
    exp_stdout = (b"".join(("CS_MARK:" + m + "\n").encode("ascii") for m in MARKS[mode])
                  + canonical(dict(mode=mode, reply=expected_reply)) + b"\n")
    need(p.stdout == exp_stdout, f"{mode} stdout mismatch: {p.stdout!r}")
    if mode != "blocked-writer":
        verify_inspection(json.loads(inspect_out.read_bytes()), True, fixture["sha256"], fixture["sha256"])
    events = parse_rot_trace(trace_path.read_text(encoding="ascii"), str(db_path.parent), mode)
    return qualify_rot_trace(events, mode)


def _shared_fd_observation(pid, fd, path, evidence, label):
    proc = Path(f"/proc/{pid}/fd")
    st = os.stat(proc / str(fd))
    p_st = path.stat()
    need((st.st_dev, st.st_ino) == (p_st.st_dev, p_st.st_ino), "shared descriptor identity differs")
    need(os.readlink(proc / str(fd)) == str(path), "shared descriptor name differs")
    info = Path(f"/proc/{pid}/fdinfo/{fd}").read_text(encoding="utf-8")
    (evidence / (label + "-fdinfo.txt")).write_text(info, encoding="utf-8")
    verify_shared_fdinfo(info)


def run_parked_reader_with_blocked_writer(folder, case_dir, db_path, source_pack, fixture, before_bytes):
    folder.mkdir()
    inspect_out = folder / "inspect.json"
    trace_path = folder / "syscalls.txt"
    mode = "pinned-read-park"
    park_marks = MARKS["pinned-read-park-prefix"]
    expected_prefix = b"".join(("CS_MARK:" + m + "\n").encode("ascii") for m in park_marks)
    cmd = ["strace", "-qq", "-yy", "-s", "256", "-e", "trace=" + STRACE_EVENTS,
           "-o", str(trace_path), sys.executable, "-B", str(HERE), "--worker",
           str(db_path), mode, str(source_pack), str(inspect_out)]
    with (folder / "stderr.txt").open("xb") as stderr:
        with subprocess.Popen(cmd, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=stderr, start_new_session=True, env=dict(os.environ, LC_ALL="C")) as child:
            messages = queue.Queue()

            def read_prefix():
                try:
                    messages.put(b"".join(child.stdout.readline() for _ in park_marks))
                except BaseException as exc:
                    messages.put(exc)

            reader = threading.Thread(target=read_prefix, daemon=True)
            reader.start()
            try:
                prefix = messages.get(timeout=120)
                reader.join(timeout=5)
                need(not isinstance(prefix, BaseException) and not reader.is_alive() and
                     child.poll() is None and prefix == expected_prefix,
                     f"pinned-read-park mismatch: {prefix!r}")
                worker_pid, status_text = _find_traced_worker_pid(child.pid, db_path, mode)
                parked_raw, parked_events = _wait_parked_trace(trace_path, str(case_dir), mode, park_marks)
                (folder / "parked.trace").write_text(parked_raw, encoding="ascii")
                (folder / "tracee.status").write_text(status_text, encoding="ascii")
                flocks = [e for e in parked_events if e[0] == "flock"]
                need(len(flocks) == 1 and flocks[0][2] == "LOCK_SH|LOCK_NB" and flocks[0][3] == 0, "parked sh flock")
                lease_fd = flocks[0][1]
                _shared_fd_observation(worker_pid, lease_fd, case_dir, folder, "parked")
                verify_shared_fdinfo((folder / "parked-fdinfo.txt").read_text(encoding="utf-8"))
                sh_d = run_contender(case_dir, "sh", folder / "contend-sh-during.json", True)
                blocked = run_normal_worker(
                    folder.parent / "blocked-writer", db_path, "blocked-writer", source_pack, fixture,
                    dict(status="LEASE_BUSY", errno=11, opened_db=False),
                )
                need(db_path.read_bytes() == before_bytes, "blocked writer mutated DB")
                child.stdin.write(b"continue\n")
                child.stdin.flush()
                suffix, _ = child.communicate(timeout=60)
                (folder / "stdout.txt").write_bytes(prefix + suffix)
                need(child.returncode == 0, f"pinned-read-park exit: rc={child.returncode}")
            finally:
                if child.poll() is None:
                    os.killpg(child.pid, signal.SIGKILL)
                    child.wait(timeout=30)
                reader.join(timeout=5)
    need((folder / "stderr.txt").read_bytes() == b"", "pinned-read-park stderr")
    exp_reply = dict(status="PINNED_OK", ref="gA", revision=1, owner="A", epoch=1, pack_digest=fixture["sha256"])
    exp_stdout = (b"".join(("CS_MARK:" + m + "\n").encode("ascii") for m in MARKS[mode]) +
                  canonical(dict(mode=mode, reply=exp_reply)) + b"\n")
    need((folder / "stdout.txt").read_bytes() == exp_stdout, "pinned-read-park full stdout")
    verify_inspection(json.loads(inspect_out.read_bytes()), True, fixture["sha256"], fixture["sha256"])
    raw = trace_path.read_text(encoding="ascii")
    need(raw.startswith(parked_raw), "pinned-read-park prefix drift")
    events = parse_rot_trace(raw, str(case_dir), mode)
    rw = qualify_rot_trace(events, mode, parked=parked_events)
    return rw, sh_d, blocked


def run_cut_worker(folder, case_dir, db_path, source_pack, fixture):
    folder.mkdir()
    inspect_out = folder / "inspect.json"
    trace_path = folder / "syscalls.txt"
    mode = "cut-before-gB-commit"
    park_marks = MARKS[mode]
    expected_prefix = b"".join(("CS_MARK:" + m + "\n").encode("ascii") for m in park_marks)
    cmd = ["strace", "-qq", "-yy", "-s", "256", "-e", "trace=" + STRACE_EVENTS,
           "-o", str(trace_path), sys.executable, "-B", str(HERE), "--worker",
           str(db_path), mode, str(source_pack), str(inspect_out)]
    with (folder / "stderr.txt").open("xb") as stderr:
        with subprocess.Popen(cmd, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=stderr, start_new_session=True, env=dict(os.environ, LC_ALL="C")) as child:
            messages = queue.Queue()

            def read_prefix():
                try:
                    messages.put(b"".join(child.stdout.readline() for _ in park_marks))
                except BaseException as exc:
                    messages.put(exc)

            reader = threading.Thread(target=read_prefix, daemon=True)
            reader.start()
            try:
                prefix = messages.get(timeout=120)
                reader.join(timeout=5)
                need(not isinstance(prefix, BaseException) and not reader.is_alive() and
                     child.poll() is None and prefix == expected_prefix,
                     f"cut-before-gB-commit mismatch: {prefix!r}")
                worker_pid, status_text = _find_traced_worker_pid(child.pid, db_path, mode)
                parked_raw, parked_events = _wait_parked_trace(trace_path, str(case_dir), mode, park_marks)
                (folder / "parked.trace").write_text(parked_raw, encoding="ascii")
                (folder / "tracee.status").write_text(status_text, encoding="ascii")
                flocks = [e for e in parked_events if e[0] == "flock"]
                need(len(flocks) == 1 and flocks[0][2] == "LOCK_EX|LOCK_NB" and flocks[0][3] == 0, "cut ex flock")
                lease_fd = flocks[0][1]
                fd_observation(worker_pid, lease_fd, case_dir, folder, "parked")
                verify_exclusive_fdinfo((folder / "parked-fdinfo.txt").read_text(encoding="utf-8"))
                ex_d = run_contender(case_dir, "ex", folder / "contend-ex-during.json", False)
                sh_d = run_contender(case_dir, "sh", folder / "contend-sh-during.json", False)
                os.kill(worker_pid, signal.SIGKILL)
                suffix, _ = child.communicate(timeout=30)
                (folder / "stdout.txt").write_bytes(prefix + suffix)
                need(not suffix and child.returncode in (0, -signal.SIGKILL),
                     f"cut trace exit: rc={child.returncode} suffix={suffix!r}")
            finally:
                if child.poll() is None:
                    os.killpg(child.pid, signal.SIGKILL)
                    child.wait(timeout=30)
                reader.join(timeout=5)
    need((folder / "stderr.txt").read_bytes() == b"", "cut stderr")
    verify_inspection(json.loads(inspect_out.read_bytes()), True, fixture["sha256"], fixture["sha256"])
    raw = trace_path.read_text(encoding="ascii")
    need(raw.startswith(parked_raw), "cut prefix drift")
    events = parse_rot_trace(raw, str(case_dir), mode, killed=True)
    return worker_pid, qualify_rot_trace(events, mode, parked=parked_events), ex_d, sh_d


def _preserve_pack(folder, label, source_pack, pack_path, fixture):
    sha = sha256_hex(pack_path.read_bytes())
    need(pack_path.stat().st_size == PACK_BYTES and sha == fixture["sha256"],
         f"{label} pack altered or deleted")
    emit(folder / f"retained-{label}-pack.json", dict(bytes=PACK_BYTES, sha256=sha))
    post = _dotnet_inspect(source_pack, pack_path, folder / f"post-inspect-{label}.json")
    verify_inspection(post, True, fixture["sha256"], fixture["sha256"])
    return sha


def _ro_reconcile(case_dir, db_path, after_bytes, cmd, out_path, expected_status):
    r = leased_admin(case_dir, db_path, cmd, shared=True)
    need(r["status"] == expected_status and r["sqlite_error"] is None, f"reconcile {out_path.name}: {r}")
    need(db_path.read_bytes() == after_bytes, "reconcile mutated DB")
    emit(out_path, r)
    return r["status"]


def _ro_reconcile_copy(after_bytes, journal_bytes, cmd, out_path, expected_status):
    with tempfile.TemporaryDirectory() as td:
        ro_db = Path(td) / "resource.db"
        ro_db.write_bytes(after_bytes)
        if journal_bytes is not None:
            Path(str(ro_db) + "-journal").write_bytes(journal_bytes)
        r = backend.operate(ro_db, cmd)
        need(ro_db.read_bytes() == after_bytes, "ro reconcile copy mutated")
    need(r["status"] == expected_status and r["sqlite_error"] is None, f"ro copy reconcile: {r}")
    emit(out_path, r)
    return r["status"]


def run_case(point, out, suite, scenario, sp_a, fx_a, sp_b, fx_b):
    states = expected_rot_states()
    case_dir = point / f"{suite}-{scenario}"
    case_dir.mkdir(mode=0o700)
    db_path = case_dir / "resource.db"
    backend.initialize(db_path)
    need(leased_admin(case_dir, db_path, ACTIVATE_A)["status"] == "ACTIVATED", "activate A")

    folder = out / suite / scenario
    folder.mkdir(parents=True)
    objects_dir = case_dir / "objects"
    _, path_a = stage_gen(objects_dir, "gA", sp_a, fx_a, suite, folder)
    need(leased_admin(case_dir, db_path, PREPARE_GA)["status"] == "PREPARED", "prepare gA")
    need(leased_admin(case_dir, db_path, PUBLISH_OPA)["status"] == "MODEL_COMMITTED", "publish gA")
    _, path_b = stage_gen(objects_dir, "gB", sp_b, fx_b, suite, folder)

    before = db_path.read_bytes()
    (folder / "before.db").write_bytes(before)

    if scenario == "pinned-reader-blocks-rotation":
        need(inspect(folder / "before.db") == states["after_gA"], "before gA sql")
        pr, sh_d, blocked = run_parked_reader_with_blocked_writer(
            folder / "pinned-reader", case_dir, db_path, sp_a, fx_a, before)
        ex_after = run_contender(case_dir, "ex", folder / "contend-ex-after.json", True)
        rot = run_normal_worker(
            folder / "rotate", db_path, "rotate-gB", sp_b, fx_b,
            dict(status="MODEL_COMMITTED", sqlite_error=None, error_stage=None, config=CONFIG))
        after = db_path.read_bytes()
        (folder / "after.db").write_bytes(after)
        need(inspect(folder / "after.db") == states["after_gB_A"], "after gB A sql")
        pgb = run_normal_worker(
            folder / "pinned-read-gB", db_path, "pinned-read-gB", sp_b, fx_b,
            dict(status="PINNED_OK", ref="gB", revision=2, owner="A", epoch=1, pack_digest=fx_b["sha256"]))
        ra_e = _ro_reconcile(case_dir, db_path, after, RECONCILE_OPA_A_EXACT, folder / "reconcile-opA-exact.json", "HISTORICAL_COMMIT")
        ra_c = _ro_reconcile(case_dir, db_path, after, RECONCILE_OPA_A_CHANGED, folder / "reconcile-opA-changed.json", "BINDING_CONFLICT")
        rb_e = _ro_reconcile(case_dir, db_path, after, RECONCILE_OPB_A_EXACT, folder / "reconcile-opB-exact.json", "HISTORICAL_COMMIT")
        rb_c = _ro_reconcile(case_dir, db_path, after, RECONCILE_OPB_A_CHANGED, folder / "reconcile-opB-changed.json", "BINDING_CONFLICT")
        sha_a = _preserve_pack(folder, "gA", sp_a, path_a, fx_a)
        sha_b = _preserve_pack(folder, "gB", sp_b, path_b, fx_b)
        assert_no_children(folder, "after-case")
        return dict(suite=suite, scenario=scenario, pinned_reader=pr, contend_sh_during=sh_d,
                    blocked_writer=blocked, contend_ex_after=ex_after, rotate=rot, pinned_gB=pgb,
                    reconcile=dict(opA_exact=ra_e, opA_changed=ra_c, opB_exact=rb_e, opB_changed=rb_c),
                    retained_gA_sha256=sha_a, retained_gB_sha256=sha_b)

    if scenario == "cross-epoch-rotation-after-takeover":
        need(leased_admin(case_dir, db_path, ACTIVATE_B)["status"] == "ACTIVATED", "activate B")
        takeover = db_path.read_bytes()
        (folder / "after-takeover.db").write_bytes(takeover)
        need(inspect(folder / "after-takeover.db") == states["after_takeover_B"], "takeover sql")
        stale = run_normal_worker(
            folder / "stale-A", db_path, "stale-A-rotate", sp_b, fx_b,
            dict(status="STALE", sqlite_error=None, error_stage=None, config=CONFIG))
        after_stale = db_path.read_bytes()
        (folder / "after-stale.db").write_bytes(after_stale)
        need(after_stale == takeover, "stale A mutated DB")
        rot = run_normal_worker(
            folder / "owner-B-rotate", db_path, "owner-B-rotate", sp_b, fx_b,
            dict(status="MODEL_COMMITTED", sqlite_error=None, error_stage=None, config=CONFIG))
        after = db_path.read_bytes()
        (folder / "after.db").write_bytes(after)
        need(inspect(folder / "after.db") == states["after_gB_B"], "after gB B sql")
        pgb = run_normal_worker(
            folder / "pinned-read-gB", db_path, "pinned-read-gB", sp_b, fx_b,
            dict(status="PINNED_OK", ref="gB", revision=2, owner="B", epoch=2, pack_digest=fx_b["sha256"]))
        ra_e = _ro_reconcile(case_dir, db_path, after, RECONCILE_OPA_A_EXACT, folder / "reconcile-opA-exact.json", "HISTORICAL_COMMIT")
        ra_c = _ro_reconcile(case_dir, db_path, after, RECONCILE_OPA_A_CHANGED, folder / "reconcile-opA-changed.json", "BINDING_CONFLICT")
        rb_e = _ro_reconcile(case_dir, db_path, after, RECONCILE_OPB_B_EXACT, folder / "reconcile-opB-exact.json", "HISTORICAL_COMMIT")
        rb_c = _ro_reconcile(case_dir, db_path, after, RECONCILE_OPB_B_CHANGED, folder / "reconcile-opB-changed.json", "BINDING_CONFLICT")
        sha_a = _preserve_pack(folder, "gA", sp_a, path_a, fx_a)
        sha_b = _preserve_pack(folder, "gB", sp_b, path_b, fx_b)
        assert_no_children(folder, "after-case")
        return dict(suite=suite, scenario=scenario, stale_A=stale, owner_B_rotate=rot, pinned_gB=pgb,
                    reconcile=dict(opA_exact=ra_e, opA_changed=ra_c, opB_exact=rb_e, opB_changed=rb_c),
                    retained_gA_sha256=sha_a, retained_gB_sha256=sha_b)

    if scenario == "conflict-and-reuse-guards":
        need(leased_admin(case_dir, db_path, PREPARE_GB)["status"] == "PREPARED", "prepare gB")
        prep_bytes = db_path.read_bytes()
        (folder / "after-prep.db").write_bytes(prep_bytes)
        need(inspect(folder / "after-prep.db") == states["after_gA_prep_gB"], "prep gB sql")
        gc = run_normal_worker(
            folder / "guard-conflict", db_path, "guard-conflict", sp_b, fx_b,
            dict(status="CONFLICT", sqlite_error=None, error_stage=None, config=CONFIG))
        need(db_path.read_bytes() == prep_bytes, "guard-conflict mutated DB")
        gr = run_normal_worker(
            folder / "guard-reuse", db_path, "guard-reuse", sp_a, fx_a,
            dict(status="INCOMPLETE_OR_REUSED", sqlite_error=None, error_stage=None, config=CONFIG))
        need(db_path.read_bytes() == prep_bytes, "guard-reuse mutated DB")
        gq = run_normal_worker(
            folder / "guard-reconcile-required", db_path, "guard-reconcile-required", sp_b, fx_b,
            dict(status="RECONCILE_REQUIRED", sqlite_error=None, error_stage=None, config=CONFIG))
        after = db_path.read_bytes()
        (folder / "after.db").write_bytes(after)
        need(after == prep_bytes and inspect(folder / "after.db") == states["after_gA_prep_gB"], "guards mutated DB")
        sha_a = _preserve_pack(folder, "gA", sp_a, path_a, fx_a)
        sha_b = _preserve_pack(folder, "gB", sp_b, path_b, fx_b)
        assert_no_children(folder, "after-case")
        return dict(suite=suite, scenario=scenario, guard_conflict=gc, guard_reuse=gr,
                    guard_reconcile_required=gq, retained_gA_sha256=sha_a, retained_gB_sha256=sha_b)

    # cut-during-gB-rotation-preserves-gA
    need(leased_admin(case_dir, db_path, PREPARE_GB)["status"] == "PREPARED", "prepare gB")
    prep_bytes = db_path.read_bytes()
    (folder / "after-prep.db").write_bytes(prep_bytes)
    need(inspect(folder / "after-prep.db") == states["after_gA_prep_gB"], "cut prep gB sql")
    pid, cut_w, ex_d, sh_d = run_cut_worker(folder / "worker", case_dir, db_path, sp_b, fx_b)
    assert_no_children(folder, "after-kill")
    ex_after = run_contender(case_dir, "ex", folder / "contend-ex-after.json", True)
    after = db_path.read_bytes()
    journal_path = Path(str(db_path) + "-journal")
    j_bytes = journal_path.read_bytes() if journal_path.is_file() else None
    if j_bytes is not None:
        (folder / "after-kill.journal").write_bytes(j_bytes)
    (folder / "after.db").write_bytes(after)
    need(after == prep_bytes and inspect(folder / "after.db") == states["after_gA_prep_gB"], "cut changed DB")
    pga = run_normal_worker(
        folder / "pinned-read-gA", db_path, "pinned-read-gA", sp_a, fx_a,
        dict(status="PINNED_OK", ref="gA", revision=1, owner="A", epoch=1, pack_digest=fx_a["sha256"]))
    ra_e = _ro_reconcile_copy(after, j_bytes, RECONCILE_OPA_A_EXACT, folder / "reconcile-opA-exact.json", "HISTORICAL_COMMIT")
    rb_u = _ro_reconcile_copy(after, j_bytes, RECONCILE_OPB_A_EXACT, folder / "reconcile-opB-exact.json", "UNKNOWN")
    sha_a = _preserve_pack(folder, "gA", sp_a, path_a, fx_a)
    sha_b = _preserve_pack(folder, "gB", sp_b, path_b, fx_b)
    assert_no_children(folder, "after-case")
    return dict(suite=suite, scenario=scenario, pid=pid, witness=cut_w,
                contend_during=[ex_d, sh_d], contend_after=ex_after,
                journal_present_after_kill=j_bytes is not None, pinned_gA=pga,
                reconcile=dict(opA_exact=ra_e, opB_exact=rb_u),
                retained_gA_sha256=sha_a, retained_gB_sha256=sha_b)


def main():
    root = hosted_root()
    need(not run("git", "-C", ROOT, "status", "--porcelain") and
         all(shutil.which(x) for x in ("dotnet", "strace", "mkfs.ext4", "findmnt", "dmsetup", "losetup", "blockdev")),
         "entry capabilities")
    out = root / "repository-sqlite-pack-generation-rotation"
    out.mkdir()
    work = Path(tempfile.mkdtemp(prefix="chunkshift-sqlite-packrot-", dir=root))
    image, point = work / "backing.img", work / "mount"
    point.mkdir()
    token = "CHUNKSHIFT-SQLITE-PACKROT-" + uuid.uuid4().hex
    name = token.lower()
    loop = device = None
    loop_attempted = mapper_attempted = created = mount_attempted = mounted = False
    try:
        with (out / "build.log").open("x", encoding="utf-8") as log:
            subprocess.run(["dotnet", "build", str(LAB / "ChunkShift.Repository.CrashLab.csproj"),
                            "-c", "Release", "--disable-build-servers"],
                           cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True)
        fixtures = {}
        for suite in SUITES:
            sp_a = out / f"{suite}-gA-source.pack"
            fx_a = invoke(["integrated-fixture", suite, sp_a], out, f"{suite}-gA-fixture")
            fixture_witness(sp_a.read_bytes(), fx_a, suite)
            sp_b = out / f"{suite}-gB-source.pack"
            fx_b = invoke(["integrated-fixture", suite, sp_b], out, f"{suite}-gB-fixture")
            fixture_witness(sp_b.read_bytes(), fx_b, suite)
            need(fx_a["pack_id"] != fx_b["pack_id"] and fx_a["sha256"] != fx_b["sha256"],
                 f"{suite}: expected distinct gA and gB packs")
            fixtures[suite] = (sp_a, fx_a, sp_b, fx_b)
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
        checked_mount(point, device, name, token, out, "fixture")
        run("sudo", "chown", f"{os.getuid()}:{os.getgid()}", "--", point)
        enable_subreaper()
        rows = []
        for suite in SUITES:
            sp_a, fx_a, sp_b, fx_b = fixtures[suite]
            for scenario in SCENARIOS:
                rows.append(run_case(point, out, suite, scenario, sp_a, fx_a, sp_b, fx_b))
        options = observed_unmount(point, device)
        mounted = mount_attempted = False
        need("rw" in options, "fixture unmount mode")
        emit(out / "cleanup.json", dict(unmounted=True, unmount_options=options,
                                        mapper_removed=True, loop_detached=True))
        emit(out / "results.json", rows)
    finally:
        need(not mount_attempted or mounted, "ambiguous mount; quarantine")
        if mounted:
            need(owned_mapper(name, token) == device and owned_loop(loop, image) == loop_id, "cleanup ownership")
            observed_unmount(point, device)
        need(not os.path.ismount(point), "mount active")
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
        manifest(out)
    from audit_sqlite_pack_generation_rotation import audit
    audit(out, json.loads((out / "summary.json").read_bytes())["commit"])


if __name__ == "__main__":
    if len(sys.argv) == 6 and sys.argv[1] == "--worker":
        worker(Path(sys.argv[2]), sys.argv[3], Path(sys.argv[4]), Path(sys.argv[5]))
    elif len(sys.argv) == 4 and sys.argv[1] == "--contend":
        contend(Path(sys.argv[2]), sys.argv[3])
    else:
        need(len(sys.argv) == 1, "invalid runner arguments")
        main()
