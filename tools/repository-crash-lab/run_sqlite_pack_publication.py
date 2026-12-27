"""Hosted-only SQLite + real .NET immutable Pack publication composition runner."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import uuid

from dm_error_preflight import owned_loop, owned_mapper, run, table
from directory_eio_oracle import BLOCK, SIZE, SECTORS
from run_directory_eio import mount_rw, observed_unmount
from run_sqlite_db_sync_eio import hosted_root, emit, manifest, ROOT
from run_sqlite_journal_sync_eio import checked_mount
from lease_lifetime_cases import enable_subreaper, assert_no_children
from integrated_crash_oracle import fixture_witness
from run import LAB, DLL, invoke

sys.path.insert(0, str(ROOT / "tools/repository-preflight"))
import protected_ref_sqlite as backend
from audit_protected_ref_sqlite import inspect
from sqlite_pack_publication_oracle import (
    QUALIFICATION, SUITES, SCENARIOS, WORKER_MODES, PACK_NAME, PACK_BYTES, NONCLAIMS,
    ACTIVATE_A, ACTIVATE_B, PREPARE_GA, PUBLISH_OPA, RECONCILE_EXACT, RECONCILE_CHANGED,
    CONFIG, CONFIG_RO, canonical, need, expected_pub_states, verify_meta,
    verify_inspection, verify_build_complete, parse_pub_trace, qualify_pub_trace,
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
         db_path.parent.parent.parent.name.startswith("chunkshift-sqlite-packpub-") and
         db_path.parent.parent.parent.parent == root and os.path.ismount(db_path.parent.parent) and
         stat.S_ISREG(db_path.stat().st_mode), "worker db outside owned fixture")
    return db_path.parent


def _dotnet_inspect(source_pack, pack_file, inspect_out):
    p = subprocess.run(["dotnet", str(DLL), "integrated-inspect", str(source_pack), str(pack_file)],
                       cwd=ROOT, capture_output=True, text=True, encoding="utf-8", timeout=120, check=False)
    need(p.returncode == 0 and not p.stderr, f"integrated-inspect failed: {p.stderr}")
    row = json.loads(p.stdout)
    emit(inspect_out, row)
    return row


def worker(db_path, mode, source_pack, inspect_out):
    need(mode in WORKER_MODES, "worker mode")
    case_dir = _validate_worker_db(db_path)
    objects_dir = case_dir / "objects"
    meta_path = objects_dir / "gA.meta.json"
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
            if not pack_file.is_file():
                mark("rejected")
                reply = dict(status="REJECTED_PACK_MISSING", sqlite_error=None, error_stage="verify")
            else:
                insp = _dotnet_inspect(source_pack, pack_file, inspect_out)
                if not insp["accepted"]:
                    mark("rejected")
                    reply = dict(status="REJECTED_PACK_INVALID", sqlite_error=None, error_stage="verify")
                elif insp["sha256"] != meta["pack_digest"] or insp["expected_sha256"] != meta["pack_digest"]:
                    mark("rejected")
                    reply = dict(status="REJECTED_BINDING_MISMATCH", sqlite_error=None, error_stage="verify")
                else:
                    mark("pack-verified")
                    if mode == "publish-verified":
                        mark("prepare-entry")
                        prep = backend.operate(db_path, PREPARE_GA, mark)
                        mark("prepare-returned")
                        need(prep["status"] == "PREPARED", "prepare failed")
                        mark("publish-entry")
                        pub = backend.operate(db_path, PUBLISH_OPA, mark)
                        mark("publish-returned")
                        reply = dict(prepare=prep, publish=pub)
                    else:
                        mark("publish-entry")
                        pub = backend.operate(db_path, PUBLISH_OPA, mark)
                        mark("publish-returned")
                        reply = pub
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


def stage_pack(objects_dir, source_pack, fixture, suite, out_folder, *,
               corrupt=False, mismatch_digest=False, omit_pack=False):
    objects_dir.mkdir(mode=0o700)
    pack_path = objects_dir / PACK_NAME
    if not omit_pack:
        built = invoke(["integrated-build", source_pack, objects_dir, "none"], out_folder, "build-pack")
        verify_build_complete(built, fixture["sha256"])
        need(pack_path.is_file() and pack_path.stat().st_size == PACK_BYTES, "staged pack size")
        if corrupt:
            data = bytearray(pack_path.read_bytes())
            data[100] ^= 1
            with pack_path.open("r+b") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
    digest = fixture["sha256"]
    if mismatch_digest:
        digest = ("0" if digest[0] != "0" else "1") + digest[1:]
    meta = dict(
        candidate="gA", suite=suite, pack_file=PACK_NAME,
        pack_id=fixture["pack_id"], pack_digest=digest,
        bytes=PACK_BYTES, frames=fixture["frames"],
    )
    verify_meta(meta, suite, digest, fixture["pack_id"])
    raw = canonical(meta) + b"\n"
    meta_path = objects_dir / "gA.meta.json"
    with meta_path.open("xb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    sync_dir(objects_dir)
    emit(out_folder / "gA.meta.json", meta)
    return meta, pack_path


def run_worker(folder, db_path, mode, source_pack, expected_reply, expected_marks):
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
    events = parse_pub_trace(trace_path.read_text(encoding="ascii"), str(db_path.parent), mode)
    return qualify_pub_trace(events, mode)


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
    meta, pack_path = stage_pack(
        objects_dir, source_pack, fixture, suite, folder,
        corrupt=(scenario == "reject-corrupt-pack"),
        mismatch_digest=(scenario == "reject-digest-mismatch"),
        omit_pack=(scenario == "reject-missing-pack"),
    )
    if scenario == "stale-owner-after-pack-verified":
        need(leased_admin(case_dir, db_path, PREPARE_GA)["status"] == "PREPARED", "stale prepare gA")
        need(leased_admin(case_dir, db_path, ACTIVATE_B)["status"] == "ACTIVATED", "stale activate B")
    before = db_path.read_bytes()
    (folder / "before.db").write_bytes(before)

    if scenario == "publish-verified":
        exp_reply = dict(
            prepare=dict(status="PREPARED", sqlite_error=None, error_stage=None, config=CONFIG),
            publish=dict(status="MODEL_COMMITTED", sqlite_error=None, error_stage=None, config=CONFIG),
        )
        exp_marks = [
            "lease-open", "lease-acquired", "pack-verified",
            "prepare-entry", "before-begin", "locked", "before-commit", "after-commit", "prepare-returned",
            "publish-entry", "before-begin", "locked", "after-ref", "after-record",
            "before-commit", "after-commit", "publish-returned", "lease-released",
        ]
        w = run_worker(folder / "worker", db_path, scenario, source_pack, exp_reply, exp_marks)
        verify_inspection(json.loads((folder / "worker/inspect.json").read_bytes()),
                          True, fixture["sha256"], fixture["sha256"])
        assert_no_children(folder, "after-worker")
        after = db_path.read_bytes()
        (folder / "after.db").write_bytes(after)
        need(inspect(folder / "after.db") == states["after_publish"], "publish sql state")
        rw_read = run_worker(
            folder / "pinned-read", db_path, "pinned-read", source_pack,
            dict(status="PINNED_OK", ref="gA", revision=1, owner="A", epoch=1, pack_digest=fixture["sha256"]),
            ["lease-open", "lease-acquired", "read-entry", "pack-verified", "read-returned", "lease-released"],
        )
        verify_inspection(json.loads((folder / "pinned-read/inspect.json").read_bytes()),
                          True, fixture["sha256"], fixture["sha256"])
        re_exact = leased_admin(case_dir, db_path, RECONCILE_EXACT, shared=True)
        re_changed = leased_admin(case_dir, db_path, RECONCILE_CHANGED, shared=True)
        need(re_exact["status"] == "HISTORICAL_COMMIT" and re_changed["status"] == "BINDING_CONFLICT", "reconcile")
        emit(folder / "reconcile-exact.json", re_exact)
        emit(folder / "reconcile-changed.json", re_changed)
        need(db_path.read_bytes() == after, "post-read db mutated")
        return dict(suite=suite, scenario=scenario, witness=w, pinned_read=rw_read,
                    reconcile_exact=re_exact["status"], reconcile_changed=re_changed["status"])

    if scenario == "reject-missing-pack":
        exp_reply = dict(status="REJECTED_PACK_MISSING", sqlite_error=None, error_stage="verify")
        w = run_worker(folder / "worker", db_path, scenario, source_pack, exp_reply,
                       ["lease-open", "lease-acquired", "rejected", "lease-released"])
        need(not (folder / "worker/inspect.json").exists(), "missing pack must not invoke inspect")
        assert_no_children(folder, "after-worker")
        after = db_path.read_bytes()
        (folder / "after.db").write_bytes(after)
        need(after == before and inspect(folder / "after.db") == states["after_activate_a"], "missing unchanged")
        return dict(suite=suite, scenario=scenario, witness=w, db_unchanged=True)

    if scenario == "reject-corrupt-pack":
        exp_reply = dict(status="REJECTED_PACK_INVALID", sqlite_error=None, error_stage="verify")
        w = run_worker(folder / "worker", db_path, scenario, source_pack, exp_reply,
                       ["lease-open", "lease-acquired", "rejected", "lease-released"])
        verify_inspection(json.loads((folder / "worker/inspect.json").read_bytes()),
                          False, fixture["sha256"])
        assert_no_children(folder, "after-worker")
        after = db_path.read_bytes()
        (folder / "after.db").write_bytes(after)
        need(after == before and inspect(folder / "after.db") == states["after_activate_a"], "corrupt unchanged")
        return dict(suite=suite, scenario=scenario, witness=w, db_unchanged=True)

    if scenario == "reject-digest-mismatch":
        exp_reply = dict(status="REJECTED_BINDING_MISMATCH", sqlite_error=None, error_stage="verify")
        w = run_worker(folder / "worker", db_path, scenario, source_pack, exp_reply,
                       ["lease-open", "lease-acquired", "rejected", "lease-released"])
        verify_inspection(json.loads((folder / "worker/inspect.json").read_bytes()),
                          True, fixture["sha256"], fixture["sha256"])
        assert_no_children(folder, "after-worker")
        after = db_path.read_bytes()
        (folder / "after.db").write_bytes(after)
        need(after == before and inspect(folder / "after.db") == states["after_activate_a"], "mismatch unchanged")
        return dict(suite=suite, scenario=scenario, witness=w, db_unchanged=True)

    exp_reply = dict(status="STALE", sqlite_error=None, error_stage=None, config=CONFIG)
    w = run_worker(folder / "worker", db_path, scenario, source_pack, exp_reply,
                   ["lease-open", "lease-acquired", "pack-verified",
                    "publish-entry", "before-begin", "locked", "publish-returned", "lease-released"])
    verify_inspection(json.loads((folder / "worker/inspect.json").read_bytes()),
                      True, fixture["sha256"], fixture["sha256"])
    assert_no_children(folder, "after-worker")
    after = db_path.read_bytes()
    (folder / "after.db").write_bytes(after)
    need(after == before and inspect(folder / "after.db") == states["after_gap_setup"], "stale unchanged")
    orphan_sha = sha256_hex(pack_path.read_bytes())
    need(orphan_sha == fixture["sha256"], "orphan pack altered or deleted")
    emit(folder / "orphan-pack.json", dict(bytes=pack_path.stat().st_size, sha256=orphan_sha))
    return dict(suite=suite, scenario=scenario, witness=w, db_unchanged=True, orphan_pack_sha256=orphan_sha)


def main():
    root = hosted_root()
    need(not run("git", "-C", ROOT, "status", "--porcelain") and
         all(shutil.which(x) for x in ("dotnet", "strace", "mkfs.ext4", "findmnt", "dmsetup", "losetup", "blockdev")),
         "entry capabilities")
    out = root / "repository-sqlite-pack-publication"
    out.mkdir()
    work = Path(tempfile.mkdtemp(prefix="chunkshift-sqlite-packpub-", dir=root))
    image, point = work / "backing.img", work / "mount"
    point.mkdir()
    token = "CHUNKSHIFT-SQLITE-PACKPUB-" + uuid.uuid4().hex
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
    from audit_sqlite_pack_publication import audit
    audit(out, json.loads((out / "summary.json").read_bytes())["commit"])


if __name__ == "__main__":
    if len(sys.argv) == 6 and sys.argv[1] == "--worker":
        worker(Path(sys.argv[2]), sys.argv[3], Path(sys.argv[4]), Path(sys.argv[5]))
    else:
        need(len(sys.argv) == 1, "invalid runner arguments")
        main()
