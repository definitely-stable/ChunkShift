"""Hosted-only SQLite + real .NET immutable Pack publication process-cuts runner."""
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
from sqlite_pack_publication_cuts_oracle import (
    QUALIFICATION, SUITES, SCENARIOS, CUT_MODES, WORKER_MODES, PARK_MARKS,
    PACK_NAME, PACK_BYTES, NONCLAIMS,
    ACTIVATE_A, ACTIVATE_B, PREPARE_GA, PUBLISH_OPA, RECONCILE_EXACT, RECONCILE_CHANGED,
    CONFIG, canonical, need, expected_pub_states, verify_meta, verify_inspection,
    verify_build_complete, verify_fdinfo, verify_contender,
    parse_cuts_trace, qualify_cuts_trace,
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
         db_path.parent.parent.parent.name.startswith("chunkshift-sqlite-packcuts-") and
         db_path.parent.parent.parent.parent == root and os.path.ismount(db_path.parent.parent) and
         stat.S_ISREG(db_path.stat().st_mode), "worker db outside owned fixture")
    return db_path.parent


def _validate_contend_dir(case_dir):
    root = hosted_root()
    need(case_dir == case_dir.resolve(strict=True) and case_dir.parent.name == "mount" and
         case_dir.parent.parent.name.startswith("chunkshift-sqlite-packcuts-") and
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
    meta_path = objects_dir / "gA.meta.json"
    park_phase = "after-commit" if mode == "cut-after-publish-before-ack" else "before-commit"

    def hook(phase):
        mark(phase)
        if mode in CUT_MODES and phase == park_phase:
            # Block until killed by the supervisor with SIGKILL.
            sys.stdin.buffer.readline()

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
            pack_file = objects_dir / meta["pack_file"]
            insp = _dotnet_inspect(source_pack, pack_file, inspect_out)
            need(insp["accepted"] is True and insp["sha256"] == meta["pack_digest"] and
                 insp["expected_sha256"] == meta["pack_digest"], "staged pack verification failed")
            mark("pack-verified")
            if mode == "cut-before-prepare-commit":
                mark("prepare-entry")
                reply = backend.operate(db_path, PREPARE_GA, hook)
                mark("prepare-returned")
            else:
                mark("publish-entry")
                reply = backend.operate(db_path, PUBLISH_OPA, hook)
                mark("publish-returned")
    finally:
        os.close(dir_fd)
    mark("lease-released")
    sys.stdout.buffer.write(canonical(dict(mode=mode, reply=reply)) + b"\n")


def leased_admin(case_dir, db_path, cmd, *, shared=False):
    fd = os.open(case_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        fcntl.flock(fd, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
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
    return meta, pack_path


def _find_traced_worker_pid(strace_pid, db_path):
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
                    b"--worker" in cmdline and str(db_path).encode("utf-8") in cmdline):
                matched.append((pid, status_text))
        if len(matched) == 1:
            return matched[0]
        time.sleep(0.05)
    raise AssertionError("timed out finding traced worker PID")


def _wait_parked_trace(trace_path, directory, mode):
    limit = time.monotonic() + 10
    while time.monotonic() < limit:
        if trace_path.exists():
            raw = trace_path.read_text(encoding="ascii")
            try:
                events = parse_cuts_trace(raw, directory, mode, partial=True)
                if [e[1] for e in events if e[0] == "mark"] == PARK_MARKS[mode]:
                    return raw, events
            except AssertionError:
                pass
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for parked trace: {mode}")


def run_cut_worker(folder, case_dir, db_path, mode, source_pack, fixture):
    folder.mkdir()
    inspect_out = folder / "inspect.json"
    trace_path = folder / "syscalls.txt"
    cmd = ["strace", "-qq", "-yy", "-s", "256", "-e", "trace=" + STRACE_EVENTS,
           "-o", str(trace_path), sys.executable, "-B", str(HERE), "--worker",
           str(db_path), mode, str(source_pack), str(inspect_out)]
    park_marks = PARK_MARKS[mode]
    expected_prefix = b"".join(("CS_MARK:" + m + "\n").encode("ascii") for m in park_marks)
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
                     f"{mode} parked worker mismatch: {prefix!r}")
                worker_pid, status_text = _find_traced_worker_pid(child.pid, db_path)
                parked_raw, parked_events = _wait_parked_trace(trace_path, str(case_dir), mode)
                (folder / "parked.trace").write_text(parked_raw, encoding="ascii")
                (folder / "tracee.status").write_text(status_text, encoding="ascii")
                flocks = [e for e in parked_events if e[0] == "flock"]
                need(len(flocks) == 1 and flocks[0][2] == "LOCK_EX|LOCK_NB" and flocks[0][3] == 0,
                     f"{mode} parked flock")
                lease_fd = flocks[0][1]
                fd_observation(worker_pid, lease_fd, case_dir, folder, "parked")
                verify_fdinfo((folder / "parked-fdinfo.txt").read_text(encoding="utf-8"))
                ex_d = run_contender(case_dir, "ex", folder / "contend-ex-during.json", False)
                sh_d = run_contender(case_dir, "sh", folder / "contend-sh-during.json", False)
                os.kill(worker_pid, signal.SIGKILL)
                suffix, _ = child.communicate(timeout=30)
                (folder / "stdout.txt").write_bytes(prefix + suffix)
                need(not suffix and child.returncode in (0, -signal.SIGKILL),
                     f"{mode} killed trace exit: rc={child.returncode} suffix={suffix!r}")
            finally:
                if child.poll() is None:
                    os.killpg(child.pid, signal.SIGKILL)
                    child.wait(timeout=30)
                reader.join(timeout=5)
    need((folder / "stderr.txt").read_bytes() == b"", f"{mode} stderr")
    verify_inspection(json.loads(inspect_out.read_bytes()), True, fixture["sha256"], fixture["sha256"])
    raw = trace_path.read_text(encoding="ascii")
    need(raw.startswith(parked_raw), f"{mode} parked prefix drift")
    events = parse_cuts_trace(raw, str(case_dir), mode, killed=True)
    witness = qualify_cuts_trace(events, mode, parked=parked_events)
    return worker_pid, witness, ex_d, sh_d


def run_normal_worker(folder, db_path, mode, source_pack, fixture, expected_reply, expected_marks):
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
    exp_stdout = (b"".join(("CS_MARK:" + m + "\n").encode("ascii") for m in expected_marks)
                  + canonical(dict(mode=mode, reply=expected_reply)) + b"\n")
    need(p.stdout == exp_stdout, f"{mode} stdout mismatch: {p.stdout!r}")
    verify_inspection(json.loads(inspect_out.read_bytes()), True, fixture["sha256"], fixture["sha256"])
    events = parse_cuts_trace(trace_path.read_text(encoding="ascii"), str(db_path.parent), mode)
    return qualify_cuts_trace(events, mode)


def _ro_reconcile_copy(after_db_bytes, journal_bytes, cmd):
    with tempfile.TemporaryDirectory() as td:
        ro_db = Path(td) / "resource.db"
        ro_db.write_bytes(after_db_bytes)
        if journal_bytes is not None:
            Path(str(ro_db) + "-journal").write_bytes(journal_bytes)
        reply = backend.operate(ro_db, cmd)
        need(ro_db.read_bytes() == after_db_bytes, "ro reconcile copy mutated")
        return reply


def _preserve_orphan_pack(folder, source_pack, pack_path, fixture):
    orphan_sha = sha256_hex(pack_path.read_bytes())
    need(pack_path.stat().st_size == PACK_BYTES and orphan_sha == fixture["sha256"],
         "orphan pack altered or deleted")
    emit(folder / "orphan-pack.json", dict(bytes=PACK_BYTES, sha256=orphan_sha))
    post = _dotnet_inspect(source_pack, pack_path, folder / "post-inspect.json")
    verify_inspection(post, True, fixture["sha256"], fixture["sha256"])
    return orphan_sha


def run_case(point, out, suite, scenario, source_pack, fixture):
    states = expected_pub_states()
    case_dir = point / f"{suite}-{scenario}"
    case_dir.mkdir(mode=0o700)
    db_path = case_dir / "resource.db"
    backend.initialize(db_path)
    need(leased_admin(case_dir, db_path, ACTIVATE_A)["status"] == "ACTIVATED", "activate A")

    folder = out / suite / scenario
    folder.mkdir(parents=True)
    objects_dir = case_dir / "objects"
    _, pack_path = stage_pack(objects_dir, source_pack, fixture, suite, folder)
    if scenario != "cut-before-prepare-commit":
        need(leased_admin(case_dir, db_path, PREPARE_GA)["status"] == "PREPARED", "setup prepare gA")

    before = db_path.read_bytes()
    (folder / "before.db").write_bytes(before)

    pid, witness, ex_d, sh_d = run_cut_worker(folder / "worker", case_dir, db_path, scenario, source_pack, fixture)
    assert_no_children(folder, "after-kill")
    ex_post = run_contender(case_dir, "ex", folder / "contend-ex-after.json", True)

    after_bytes = db_path.read_bytes()
    journal_path = Path(str(db_path) + "-journal")
    j_bytes = journal_path.read_bytes() if journal_path.is_file() else None
    if j_bytes is not None:
        (folder / "after-kill.journal").write_bytes(j_bytes)

    if scenario == "cut-before-prepare-commit":
        (folder / "after.db").write_bytes(after_bytes)
        need(after_bytes == before and inspect(folder / "after.db") == states["after_activate_a"],
             "cut-before-prepare-commit db changed")
        ro = _ro_reconcile_copy(after_bytes, j_bytes, RECONCILE_EXACT)
        need(ro["status"] == "UNKNOWN" and ro["sqlite_error"] is None, "cut-before-prepare ro reconcile")
        emit(folder / "ro-reconcile.json", ro)
        orphan_sha = _preserve_orphan_pack(folder, source_pack, pack_path, fixture)
        return dict(suite=suite, scenario=scenario, pid=pid, witness=witness,
                    contend_during=[ex_d, sh_d], contend_after=ex_post,
                    journal_present_after_kill=j_bytes is not None,
                    ro_reconcile=ro["status"], orphan_pack_sha256=orphan_sha)

    if scenario == "cut-before-publish-commit":
        (folder / "after.db").write_bytes(after_bytes)
        need(after_bytes == before and inspect(folder / "after.db") == states["after_setup"],
             "cut-before-publish-commit db changed")
        ro = _ro_reconcile_copy(after_bytes, j_bytes, RECONCILE_EXACT)
        need(ro["status"] == "UNKNOWN" and ro["sqlite_error"] is None, "cut-before-publish ro reconcile")
        emit(folder / "ro-reconcile.json", ro)
        orphan_sha = _preserve_orphan_pack(folder, source_pack, pack_path, fixture)
        return dict(suite=suite, scenario=scenario, pid=pid, witness=witness,
                    contend_during=[ex_d, sh_d], contend_after=ex_post,
                    journal_present_after_kill=j_bytes is not None,
                    ro_reconcile=ro["status"], orphan_pack_sha256=orphan_sha)

    if scenario == "cut-after-publish-before-ack":
        need(j_bytes is None, "journal remained after post-commit kill")
        (folder / "after.db").write_bytes(after_bytes)
        need(inspect(folder / "after.db") == states["after_publish"], "post-commit sql mismatch")
        rw_read = run_normal_worker(
            folder / "pinned-read", db_path, "pinned-read", source_pack, fixture,
            dict(status="PINNED_OK", ref="gA", revision=1, owner="A", epoch=1, pack_digest=fixture["sha256"]),
            ["lease-open", "lease-acquired", "read-entry", "pack-verified", "read-returned", "lease-released"],
        )
        re_exact = leased_admin(case_dir, db_path, RECONCILE_EXACT, shared=True)
        re_changed = leased_admin(case_dir, db_path, RECONCILE_CHANGED, shared=True)
        need(re_exact["status"] == "HISTORICAL_COMMIT" and re_changed["status"] == "BINDING_CONFLICT",
             "post-commit reconcile")
        emit(folder / "reconcile-exact.json", re_exact)
        emit(folder / "reconcile-changed.json", re_changed)
        need(db_path.read_bytes() == after_bytes, "post-commit db mutated by readers")
        return dict(suite=suite, scenario=scenario, pid=pid, witness=witness,
                    contend_during=[ex_d, sh_d], contend_after=ex_post,
                    journal_present_after_kill=False, pinned_read=rw_read,
                    reconcile_exact=re_exact["status"], reconcile_changed=re_changed["status"])

    # takeover-fences-killed-owner-retry
    (folder / "after-kill.db").write_bytes(after_bytes)
    need(after_bytes == before, "takeover db changed by kill before commit")
    act_b = leased_admin(case_dir, db_path, ACTIVATE_B)
    need(act_b["status"] == "ACTIVATED", "takeover activate B")
    takeover_bytes = db_path.read_bytes()
    (folder / "after-takeover.db").write_bytes(takeover_bytes)
    need(inspect(folder / "after-takeover.db") == states["after_gap_setup"], "takeover sql mismatch")
    retry = run_normal_worker(
        folder / "retry", db_path, "stale-retry", source_pack, fixture,
        dict(status="STALE", sqlite_error=None, error_stage=None, config=CONFIG),
        ["lease-open", "lease-acquired", "pack-verified", "publish-entry",
         "before-begin", "locked", "publish-returned", "lease-released"],
    )
    assert_no_children(folder, "after-retry")
    final_bytes = db_path.read_bytes()
    (folder / "after.db").write_bytes(final_bytes)
    need(final_bytes == takeover_bytes and inspect(folder / "after.db") == states["after_gap_setup"],
         "stale-retry mutated db")
    ro = _ro_reconcile_copy(final_bytes, None, RECONCILE_EXACT)
    need(ro["status"] == "UNKNOWN" and ro["sqlite_error"] is None, "takeover ro reconcile")
    emit(folder / "ro-reconcile.json", ro)
    orphan_sha = _preserve_orphan_pack(folder, source_pack, pack_path, fixture)
    return dict(suite=suite, scenario=scenario, pid=pid, witness=witness,
                contend_during=[ex_d, sh_d], contend_after=ex_post,
                journal_present_after_kill=j_bytes is not None,
                takeover_status=act_b["status"], retry_witness=retry,
                ro_reconcile=ro["status"], orphan_pack_sha256=orphan_sha)


def main():
    root = hosted_root()
    need(not run("git", "-C", ROOT, "status", "--porcelain") and
         all(shutil.which(x) for x in ("dotnet", "strace", "mkfs.ext4", "findmnt", "dmsetup", "losetup", "blockdev")),
         "entry capabilities")
    out = root / "repository-sqlite-pack-publication-cuts"
    out.mkdir()
    work = Path(tempfile.mkdtemp(prefix="chunkshift-sqlite-packcuts-", dir=root))
    image, point = work / "backing.img", work / "mount"
    point.mkdir()
    token = "CHUNKSHIFT-SQLITE-PACKCUTS-" + uuid.uuid4().hex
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
        # The isolated subreaper must not adopt compiler/MSBuild servers or
        # preparation helpers. Activate only after all build/mount setup.
        enable_subreaper()
        rows = []
        for suite in SUITES:
            sp, fx = fixtures[suite]
            for scenario in SCENARIOS:
                rows.append(run_case(point, out, suite, scenario, sp, fx))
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
    from audit_sqlite_pack_publication_cuts import audit
    audit(out, json.loads((out / "summary.json").read_bytes())["commit"])


if __name__ == "__main__":
    if len(sys.argv) == 6 and sys.argv[1] == "--worker":
        worker(Path(sys.argv[2]), sys.argv[3], Path(sys.argv[4]), Path(sys.argv[5]))
    elif len(sys.argv) == 4 and sys.argv[1] == "--contend":
        contend(Path(sys.argv[2]), sys.argv[3])
    else:
        need(len(sys.argv) == 1, "invalid runner arguments")
        main()
