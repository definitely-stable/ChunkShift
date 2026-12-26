"""Hosted-only SQLite native Linux directory-lease composition runner."""
import errno
import fcntl
import json
import os
from pathlib import Path
import queue
import re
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

sys.path.insert(0, str(ROOT / "tools/repository-preflight"))
import protected_ref_sqlite as backend
from audit_protected_ref_sqlite import inspect
from sqlite_native_lease_oracle import (
    QUALIFICATION, SCENARIOS, WORKER_MODES, NONCLAIMS,
    ACTIVATE_A, ACTIVATE_B, PREPARE_GA, PUBLISH_OPA, RECONCILE_EXACT, RECONCILE_CHANGED,
    CONFIG, CONFIG_RO, canonical, need, expected_states,
    verify_fdinfo, verify_contender, parse_lease_trace, qualify_lease_trace,
)

HERE = Path(__file__).resolve()
STRACE_EVENTS = (
    "%file,close,write,writev,pwrite64,pwritev,pwritev2,"
    "fsync,fdatasync,ftruncate,read,readv,pread64,preadv,preadv2,"
    "fcntl,flock,dup,dup2,dup3,close_range,unshare"
)
PARK_PREFIX = [
    "lease-open", "lease-acquired", "entry", "before-begin",
    "locked", "after-ref", "after-record", "before-commit",
]
MODE_COMMANDS = {
    "leased-publish": PUBLISH_OPA,
    "reconcile-exact": RECONCILE_EXACT,
    "reconcile-changed": RECONCILE_CHANGED,
    "lease-busy": PUBLISH_OPA,
    "unleased-stale-fenced": PUBLISH_OPA,
    "lease-gap-fenced": PUBLISH_OPA,
    "leased-kill-before-commit": PUBLISH_OPA,
}


def mark(phase):
    data = ("CS_MARK:" + phase + "\n").encode("ascii")
    need(os.write(1, data) == len(data), "marker write")


def _validate_worker_db(db_path):
    root = hosted_root()
    need(db_path == db_path.resolve(strict=True) and db_path.name == "resource.db" and
         db_path.parent.name.startswith("private-") and db_path.parent.parent.name == "mount" and
         db_path.parent.parent.parent.name.startswith("chunkshift-sqlite-lease-") and
         db_path.parent.parent.parent.parent == root and os.path.ismount(db_path.parent.parent) and
         stat.S_ISREG(db_path.stat().st_mode), "worker db outside owned fixture")
    return db_path.parent


def worker(db_path, mode):
    need(mode in WORKER_MODES, "worker mode")
    private_dir = _validate_worker_db(db_path)
    point = private_dir.parent
    cmd = MODE_COMMANDS[mode]

    def hook(phase):
        mark(phase)
        if mode in ("leased-publish", "leased-kill-before-commit") and phase == "before-commit":
            need(sys.stdin.buffer.readline() == b"continue\n", "release protocol")
            mark("released")

    if mode == "unleased-stale-fenced":
        mark("entry")
        reply = backend.operate(db_path, cmd, hook)
        mark("returned")
        sys.stdout.buffer.write(canonical(dict(mode=mode, reply=reply)) + b"\n")
        return

    mark("lease-open")
    dir_fd = os.open(private_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        st_fd = os.fstat(dir_fd)
        st_path = private_dir.stat(follow_symlinks=False)
        need((st_fd.st_dev, st_fd.st_ino) == (st_path.st_dev, st_path.st_ino) and
             st_fd.st_dev == point.stat().st_dev and stat.S_ISDIR(st_fd.st_mode), "lease dir identity")
        op = (fcntl.LOCK_SH if mode.startswith("reconcile-") else fcntl.LOCK_EX) | fcntl.LOCK_NB
        try:
            fcntl.flock(dir_fd, op)
        except OSError as exc:
            if exc.errno not in (errno.EAGAIN, errno.EWOULDBLOCK):
                raise
            os.close(dir_fd)
            dir_fd = -1
            mark("lease-refused")
            reply = dict(status="UNKNOWN", lease_error="EAGAIN", sqlite_error=None, error_stage="lease", config=None)
            sys.stdout.buffer.write(canonical(dict(mode=mode, reply=reply)) + b"\n")
            return
        mark("lease-acquired")
        mark("entry")
        reply = backend.operate(db_path, cmd, hook)
        mark("returned")
    finally:
        if dir_fd >= 0:
            os.close(dir_fd)
    mark("lease-released")
    sys.stdout.buffer.write(canonical(dict(mode=mode, reply=reply)) + b"\n")


def contend(private_dir, mode):
    need(mode in ("ex", "sh"), "contender mode")
    root = hosted_root()
    need(private_dir == private_dir.resolve(strict=True) and private_dir.name.startswith("private-") and
         private_dir.parent.name == "mount" and private_dir.parent.parent.name.startswith("chunkshift-sqlite-lease-") and
         private_dir.parent.parent.parent == root and os.path.ismount(private_dir.parent),
         "contender dir outside owned fixture")
    op = (fcntl.LOCK_EX if mode == "ex" else fcntl.LOCK_SH) | fcntl.LOCK_NB
    fd = os.open(private_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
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
               directory=str(private_dir), pid=os.getpid())
    sys.stdout.buffer.write(canonical(row) + b"\n")


def run_contender(private_dir, mode, out_path, expected_acquired):
    p = subprocess.run([sys.executable, "-B", str(HERE), "--contend", str(private_dir), mode],
                       cwd=ROOT, capture_output=True, timeout=30, env=dict(os.environ, LC_ALL="C"))
    need(p.returncode == 0 and not p.stderr and p.stdout.endswith(b"\n"), "contender process failed")
    row = json.loads(p.stdout[:-1])
    verify_contender(row, mode, expected_acquired)
    emit(out_path, row)
    return row


def leased_admin(private_dir, db_path, cmd):
    fd = os.open(private_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return backend.operate(db_path, cmd)
    finally:
        os.close(fd)


def _strace_cmd(db_path, mode, prefix):
    return ["strace", "-ff", "-qq", "-yy", "-s", "256", "-e", "trace=" + STRACE_EVENTS,
            "-o", str(prefix), sys.executable, "-B", str(HERE), "--worker", str(db_path), mode]


def _wait_parked_trace(folder, child, directory, mode):
    limit = time.monotonic() + 10
    while time.monotonic() < limit:
        traces = list(folder.glob("trace.*"))
        if len(traces) == 1 and traces[0].suffix[1:].isdigit():
            raw = traces[0].read_text(encoding="ascii")
            try:
                events = parse_lease_trace(raw, directory, mode, partial=True)
                if [e[1] for e in events if e[0] == "mark"] == PARK_PREFIX:
                    return traces[0], int(traces[0].suffix[1:]), raw, events
            except AssertionError:
                pass
        time.sleep(0.05)
    raise AssertionError("timed out waiting for parked trace")


def run_simple(folder, db_path, mode, expected_reply, expected_marks):
    folder.mkdir()
    cmd = _strace_cmd(db_path, mode, folder / "trace")
    p = subprocess.run(cmd, cwd=ROOT, capture_output=True, timeout=60, env=dict(os.environ, LC_ALL="C"))
    (folder / "stdout.txt").write_bytes(p.stdout)
    (folder / "stderr.txt").write_bytes(p.stderr)
    traces = list(folder.glob("trace.*"))
    need(p.returncode == 0 and not p.stderr and len(traces) == 1 and traces[0].suffix[1:].isdigit(),
         f"{mode} worker/trace")
    traces[0].rename(folder / "syscalls.txt")
    expected_stdout = (b"".join(("CS_MARK:" + m + "\n").encode("ascii") for m in expected_marks)
                       + canonical(dict(mode=mode, reply=expected_reply)) + b"\n")
    need(p.stdout == expected_stdout, f"{mode} stdout mismatch")
    events = parse_lease_trace((folder / "syscalls.txt").read_text(encoding="ascii"),
                               str(db_path.parent), mode)
    return qualify_lease_trace(events, mode)


def run_parked(folder, private_dir, db_path, mode, kill_worker):
    folder.mkdir()
    cmd = _strace_cmd(db_path, mode, folder / "trace")
    with (folder / "stderr.txt").open("xb") as stderr:
        with subprocess.Popen(cmd, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=stderr, start_new_session=True, env=dict(os.environ, LC_ALL="C")) as child:
            messages = queue.Queue()

            def read_prefix():
                try:
                    messages.put(b"".join(child.stdout.readline() for _ in PARK_PREFIX))
                except BaseException as exc:
                    messages.put(exc)

            reader = threading.Thread(target=read_prefix, daemon=True)
            reader.start()
            try:
                prefix = messages.get(timeout=60)
                reader.join(timeout=5)
                need(not reader.is_alive() and child.poll() is None and
                     prefix == b"".join(("CS_MARK:" + p + "\n").encode("ascii") for p in PARK_PREFIX),
                     f"{mode} parked worker")
                trace, pid, parked_raw, parked_events = _wait_parked_trace(
                    folder, child, str(private_dir), mode)
                (folder / "parked.trace").write_text(parked_raw, encoding="ascii")
                flocks = [e for e in parked_events if e[0] == "flock"]
                need(len(flocks) == 1 and flocks[0][2] == "LOCK_EX|LOCK_NB" and flocks[0][3] == 0,
                     "parked flock")
                lease_fd = flocks[0][1]
                status = Path(f"/proc/{pid}/status").read_text(encoding="ascii")
                (folder / "tracee.status").write_text(status, encoding="ascii")
                fd_observation(pid, lease_fd, private_dir, folder, "parked")
                verify_fdinfo((folder / "parked-fdinfo.txt").read_text(encoding="utf-8"))
                ex_row = run_contender(private_dir, "ex", folder / "contend-ex-during.json", False)
                sh_row = run_contender(private_dir, "sh", folder / "contend-sh-during.json", False)
                if kill_worker:
                    os.kill(pid, signal.SIGKILL)
                    suffix, _ = child.communicate(timeout=30)
                    (folder / "stdout.txt").write_bytes(prefix + suffix)
                    need(not suffix and child.returncode in (0, -signal.SIGKILL), "killed trace exit")
                else:
                    child.stdin.write(b"continue\n")
                    child.stdin.flush()
                    suffix, _ = child.communicate(timeout=60)
                    (folder / "stdout.txt").write_bytes(prefix + suffix)
                    need(child.returncode == 0, f"{mode} worker exit")
                need(list(folder.glob("trace.*")) == [trace], "trace population")
            finally:
                if child.poll() is None:
                    os.killpg(child.pid, signal.SIGKILL)
                    child.wait(timeout=30)
                reader.join(timeout=5)
    trace.rename(folder / "syscalls.txt")
    need((folder / "stderr.txt").read_bytes() == b"", f"{mode} stderr")
    raw = (folder / "syscalls.txt").read_text(encoding="ascii")
    need(raw.startswith(parked_raw), "parked prefix drift")
    events = parse_lease_trace(raw, str(private_dir), mode, killed=kill_worker)
    witness = qualify_lease_trace(events, mode, parked=parked_events)
    if not kill_worker:
        exp_reply = dict(status="MODEL_COMMITTED", sqlite_error=None, error_stage=None, config=CONFIG)
        exp_marks = PARK_PREFIX + ["released", "after-commit", "returned", "lease-released"]
        need((folder / "stdout.txt").read_bytes() ==
             b"".join(("CS_MARK:" + m + "\n").encode("ascii") for m in exp_marks)
             + canonical(dict(mode=mode, reply=exp_reply)) + b"\n", "publish stdout mismatch")
    return pid, witness, ex_row, sh_row


def _setup_private(point, idx):
    d = point / f"private-{idx}"
    d.mkdir(mode=0o700)
    db = d / "resource.db"
    backend.initialize(db)
    return d, db


def run_scenarios(point, out):
    states = expected_states()
    results = []

    # 1. leased-publish
    d, db = _setup_private(point, 1)
    folder = out / "leased-publish"
    folder.mkdir()
    need(leased_admin(d, db, ACTIVATE_A)["status"] == "ACTIVATED", "s1 activate A")
    need(leased_admin(d, db, PREPARE_GA)["status"] == "PREPARED", "s1 prepare gA")
    before = db.read_bytes()
    (folder / "before.db").write_bytes(before)
    need(inspect(folder / "before.db") == states["after_setup"], "s1 before sql")
    pid, witness, ex_d, sh_d = run_parked(folder / "publish", d, db, "leased-publish", False)
    assert_no_children(folder, "after-publish")
    ex_post = run_contender(d, "ex", folder / "contend-ex-after.json", True)
    after = db.read_bytes()
    (folder / "after.db").write_bytes(after)
    need(inspect(folder / "after.db") == states["after_publish"], "s1 after sql")
    re_exact = run_simple(folder / "reconcile-exact", db, "reconcile-exact",
                          dict(status="HISTORICAL_COMMIT", sqlite_error=None, error_stage=None, config=CONFIG_RO),
                          ["lease-open", "lease-acquired", "entry", "returned", "lease-released"])
    re_changed = run_simple(folder / "reconcile-changed", db, "reconcile-changed",
                            dict(status="BINDING_CONFLICT", sqlite_error=None, error_stage=None, config=CONFIG_RO),
                            ["lease-open", "lease-acquired", "entry", "returned", "lease-released"])
    need(db.read_bytes() == after and not Path(str(db) + "-journal").exists(), "s1 post-reconcile unchanged")
    results.append(dict(scenario="leased-publish", pid=pid, witness=witness,
                        reconcile_exact=re_exact, reconcile_changed=re_changed,
                        contend_during=[ex_d, sh_d], contend_after=ex_post))

    # 2. lease-busy
    d, db = _setup_private(point, 2)
    folder = out / "lease-busy"
    folder.mkdir()
    need(leased_admin(d, db, ACTIVATE_A)["status"] == "ACTIVATED", "s2 activate A")
    need(leased_admin(d, db, PREPARE_GA)["status"] == "PREPARED", "s2 prepare gA")
    before = db.read_bytes()
    (folder / "before.db").write_bytes(before)
    holder = os.open(d, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        w2 = run_simple(folder / "worker", db, "lease-busy",
                        dict(status="UNKNOWN", lease_error="EAGAIN", sqlite_error=None, error_stage="lease", config=None),
                        ["lease-open", "lease-refused"])
    finally:
        os.close(holder)
    assert_no_children(folder, "after-busy")
    after = db.read_bytes()
    (folder / "after.db").write_bytes(after)
    need(after == before and inspect(folder / "after.db") == states["after_setup"], "s2 unchanged")
    results.append(dict(scenario="lease-busy", witness=w2, db_unchanged=True))

    # 3. unleased-stale-fenced
    d, db = _setup_private(point, 3)
    folder = out / "unleased-stale-fenced"
    folder.mkdir()
    need(leased_admin(d, db, ACTIVATE_A)["status"] == "ACTIVATED", "s3 activate A")
    need(leased_admin(d, db, ACTIVATE_B)["status"] == "ACTIVATED", "s3 activate B")
    before = db.read_bytes()
    (folder / "before.db").write_bytes(before)
    w3 = run_simple(folder / "worker", db, "unleased-stale-fenced",
                    dict(status="STALE", sqlite_error=None, error_stage=None, config=CONFIG),
                    ["entry", "before-begin", "locked", "returned"])
    assert_no_children(folder, "after-unleased")
    after = db.read_bytes()
    (folder / "after.db").write_bytes(after)
    need(after == before and inspect(folder / "after.db") == states["after_activate_b"], "s3 unchanged")
    results.append(dict(scenario="unleased-stale-fenced", witness=w3, db_unchanged=True))

    # 4. lease-gap-fenced
    d, db = _setup_private(point, 4)
    folder = out / "lease-gap-fenced"
    folder.mkdir()
    need(leased_admin(d, db, ACTIVATE_A)["status"] == "ACTIVATED", "s4 activate A")
    need(leased_admin(d, db, PREPARE_GA)["status"] == "PREPARED", "s4 prepare gA")
    need(leased_admin(d, db, ACTIVATE_B)["status"] == "ACTIVATED", "s4 activate B")
    before = db.read_bytes()
    (folder / "before.db").write_bytes(before)
    w4 = run_simple(folder / "worker", db, "lease-gap-fenced",
                    dict(status="STALE", sqlite_error=None, error_stage=None, config=CONFIG),
                    ["lease-open", "lease-acquired", "entry", "before-begin", "locked", "returned", "lease-released"])
    assert_no_children(folder, "after-gap")
    after = db.read_bytes()
    (folder / "after.db").write_bytes(after)
    need(after == before and inspect(folder / "after.db") == states["after_gap_setup"], "s4 unchanged")
    results.append(dict(scenario="lease-gap-fenced", witness=w4, db_unchanged=True))

    # 5. leased-kill-before-commit
    d, db = _setup_private(point, 5)
    folder = out / "leased-kill-before-commit"
    folder.mkdir()
    need(leased_admin(d, db, ACTIVATE_A)["status"] == "ACTIVATED", "s5 activate A")
    need(leased_admin(d, db, PREPARE_GA)["status"] == "PREPARED", "s5 prepare gA")
    before = db.read_bytes()
    (folder / "before.db").write_bytes(before)
    pid, w5, ex_d, sh_d = run_parked(folder / "kill", d, db, "leased-kill-before-commit", True)
    assert_no_children(folder, "after-kill")
    ex_post = run_contender(d, "ex", folder / "contend-ex-after.json", True)
    after_kill = db.read_bytes()
    (folder / "after-kill.db").write_bytes(after_kill)
    need(after_kill == before, "s5 db changed by kill before commit")
    journal = Path(str(db) + "-journal")
    j_present = journal.is_file()
    if j_present:
        (folder / "after-kill.journal").write_bytes(journal.read_bytes())
    with tempfile.TemporaryDirectory() as td:
        ro_db = Path(td) / "resource.db"
        ro_db.write_bytes(after_kill)
        if j_present:
            Path(str(ro_db) + "-journal").write_bytes((folder / "after-kill.journal").read_bytes())
        ro_reply = backend.operate(ro_db, RECONCILE_EXACT)
        need(ro_db.read_bytes() == after_kill, "s5 ro copy mutated")
    # Without a committed header, SQLite RO reconcile returns UNKNOWN with
    # sqlite_error=None; hot-journal rollback cases stay covered by 9b.3c.1/2.
    need(ro_reply["status"] == "UNKNOWN" and ro_reply["sqlite_error"] is None, "s5 ro reconcile reply")
    emit(folder / "ro-reconcile.json", ro_reply)
    act_b = leased_admin(d, db, ACTIVATE_B)
    need(act_b["status"] == "ACTIVATED", "s5 post-kill activate B")
    final_db = db.read_bytes()
    (folder / "after-activate-b.db").write_bytes(final_db)
    need(inspect(folder / "after-activate-b.db") == states["after_gap_setup"], "s5 final sql")
    results.append(dict(scenario="leased-kill-before-commit", pid=pid, witness=w5,
                        contend_during=[ex_d, sh_d], contend_after=ex_post,
                        journal_present_after_kill=j_present, ro_reconcile=ro_reply,
                        post_kill_activate_b=act_b))
    return results


def main():
    enable_subreaper()
    root = hosted_root()
    need(not run("git", "-C", ROOT, "status", "--porcelain") and
         all(shutil.which(x) for x in ("strace", "mkfs.ext4", "findmnt", "dmsetup", "losetup", "blockdev")),
         "entry capabilities")
    out = root / "repository-sqlite-native-lease"
    out.mkdir()
    work = Path(tempfile.mkdtemp(prefix="chunkshift-sqlite-lease-", dir=root))
    image, point = work / "backing.img", work / "mount"
    point.mkdir()
    token = "CHUNKSHIFT-SQLITE-LEASE-" + uuid.uuid4().hex
    name = token.lower()
    loop = device = None
    loop_attempted = mapper_attempted = created = mount_attempted = mounted = False
    try:
        db = sqlite3.connect(":memory:")
        try:
            source_id = db.execute("SELECT sqlite_source_id()").fetchone()[0]
        finally:
            db.close()
        emit(out / "summary.json", dict(
            commit=run("git", "-C", ROOT, "rev-parse", "HEAD"),
            machine=os.uname().machine, kernel=os.uname().release,
            sqlite=sqlite3.sqlite_version, sqlite_source_id=source_id,
            python=sys.version.split()[0], strace=run("strace", "-V"),
            qualification=QUALIFICATION, **NONCLAIMS,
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
        rows = run_scenarios(point, out)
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
    from audit_sqlite_native_lease import audit
    audit(out, json.loads((out / "summary.json").read_bytes())["commit"])


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--worker":
        worker(Path(sys.argv[2]), sys.argv[3])
    elif len(sys.argv) == 4 and sys.argv[1] == "--contend":
        contend(Path(sys.argv[2]), sys.argv[3])
    else:
        need(len(sys.argv) == 1, "invalid runner arguments")
        main()
