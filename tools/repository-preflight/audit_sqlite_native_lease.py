"""Standalone replay auditor for SQLite native directory-lease composition."""
import argparse
from hashlib import sha256
from pathlib import Path, PurePosixPath
import re

from audit_protected_ref_sqlite import inspect
from audit_sqlite_db_sync_eio import load
from sqlite_journal_sync_eio_oracle import mount_evidence
from sqlite_native_lease_oracle import (
    SIZE, QUALIFICATION, NONCLAIMS, CONFIG, CONFIG_RO, canonical, need,
    expected_states, verify_fdinfo, verify_contender, parse_lease_trace, qualify_lease_trace,
)


def _check_no_children(path):
    row = load(path) if path.read_bytes().endswith(b"\n") else None
    if row is None:
        import json
        row = json.loads(path.read_bytes())
    need(row.get("no_children") is True and row.get("children") == [], f"orphan children: {path.name}")


def _directory_from_trace(raw):
    m = re.search(r'"--worker", "(/[^"]+)/resource\.db", "', raw)
    need(m is not None, "missing worker db path in trace")
    return m[1]


def _replay_simple(folder, mode, expected_reply, expected_marks):
    raw = (folder / "syscalls.txt").read_text(encoding="ascii")
    directory = _directory_from_trace(raw)
    events = parse_lease_trace(raw, directory, mode)
    witness = qualify_lease_trace(events, mode)
    exp_stdout = (b"".join(("CS_MARK:" + m + "\n").encode("ascii") for m in expected_marks)
                  + canonical(dict(mode=mode, reply=expected_reply)) + b"\n")
    need((folder / "stdout.txt").read_bytes() == exp_stdout and (folder / "stderr.txt").read_bytes() == b"",
         f"{mode} stdout/stderr")
    return witness


def _replay_parked(folder, mode, kill_worker):
    raw = (folder / "syscalls.txt").read_text(encoding="ascii")
    park = (folder / "parked.trace").read_text(encoding="ascii")
    need(raw.startswith(park), f"{mode} parked prefix")
    directory = _directory_from_trace(raw)
    pe = parse_lease_trace(park, directory, mode, partial=True)
    ev = parse_lease_trace(raw, directory, mode, killed=kill_worker)
    witness = qualify_lease_trace(ev, mode, parked=pe)
    verify_fdinfo((folder / "parked-fdinfo.txt").read_text(encoding="utf-8"))
    status = (folder / "tracee.status").read_text(encoding="ascii")
    pid_match = re.search(r"^Pid:\s+(\d+)\s*$", status, re.M)
    need(pid_match is not None, "missing Pid in tracee.status")
    pid = int(pid_match[1])
    ex_d = load(folder / "contend-ex-during.json")
    sh_d = load(folder / "contend-sh-during.json")
    verify_contender(ex_d, "ex", False)
    verify_contender(sh_d, "sh", False)
    need(ex_d["directory"] == sh_d["directory"] == directory, "contender directory mismatch")
    need((folder / "stderr.txt").read_bytes() == b"", f"{mode} stderr")
    if not kill_worker:
        exp_reply = dict(status="MODEL_COMMITTED", sqlite_error=None, error_stage=None, config=CONFIG)
        exp_marks = ["lease-open", "lease-acquired", "entry", "before-begin", "locked",
                     "after-ref", "after-record", "before-commit", "released", "after-commit",
                     "returned", "lease-released"]
        need((folder / "stdout.txt").read_bytes() ==
             b"".join(("CS_MARK:" + m + "\n").encode("ascii") for m in exp_marks)
             + canonical(dict(mode=mode, reply=exp_reply)) + b"\n", "publish stdout")
    else:
        exp_marks = ["lease-open", "lease-acquired", "entry", "before-begin", "locked",
                     "after-ref", "after-record", "before-commit"]
        need((folder / "stdout.txt").read_bytes() ==
             b"".join(("CS_MARK:" + m + "\n").encode("ascii") for m in exp_marks), "kill stdout")
    return pid, witness, ex_d, sh_d


def audit(root, head):
    paths = {p.relative_to(root).as_posix(): p for p in root.rglob("*") if p.is_file() and p.name != "sha256.txt"}
    need(all(not p.is_symlink() and p.stat().st_size <= SIZE for p in paths.values()), "artifact cap/type")
    manifest = "".join(sha256(p.read_bytes()).hexdigest() + "  " + n + "\n" for n, p in sorted(paths.items()))
    need((root / "sha256.txt").read_bytes() == manifest.encode("ascii"), "sha256.txt mismatch")

    expected_names = {
        "summary.json", "results.json", "cleanup.json",
        "fixture-mount-options.txt", "fixture-effective-options.txt",
        # 1. leased-publish
        "leased-publish/before.db", "leased-publish/after.db",
        "leased-publish/after-publish-children.json", "leased-publish/contend-ex-after.json",
        "leased-publish/publish/parked.trace", "leased-publish/publish/syscalls.txt",
        "leased-publish/publish/stdout.txt", "leased-publish/publish/stderr.txt",
        "leased-publish/publish/tracee.status", "leased-publish/publish/parked-fdinfo.txt",
        "leased-publish/publish/contend-ex-during.json", "leased-publish/publish/contend-sh-during.json",
        "leased-publish/reconcile-exact/syscalls.txt", "leased-publish/reconcile-exact/stdout.txt",
        "leased-publish/reconcile-exact/stderr.txt",
        "leased-publish/reconcile-changed/syscalls.txt", "leased-publish/reconcile-changed/stdout.txt",
        "leased-publish/reconcile-changed/stderr.txt",
        # 2. lease-busy
        "lease-busy/before.db", "lease-busy/after.db", "lease-busy/after-busy-children.json",
        "lease-busy/worker/syscalls.txt", "lease-busy/worker/stdout.txt", "lease-busy/worker/stderr.txt",
        # 3. unleased-stale-fenced
        "unleased-stale-fenced/before.db", "unleased-stale-fenced/after.db",
        "unleased-stale-fenced/after-unleased-children.json",
        "unleased-stale-fenced/worker/syscalls.txt", "unleased-stale-fenced/worker/stdout.txt",
        "unleased-stale-fenced/worker/stderr.txt",
        # 4. lease-gap-fenced
        "lease-gap-fenced/before.db", "lease-gap-fenced/after.db",
        "lease-gap-fenced/after-gap-children.json",
        "lease-gap-fenced/worker/syscalls.txt", "lease-gap-fenced/worker/stdout.txt",
        "lease-gap-fenced/worker/stderr.txt",
        # 5. leased-kill-before-commit
        "leased-kill-before-commit/before.db", "leased-kill-before-commit/after-kill.db",
        "leased-kill-before-commit/after-activate-b.db",
        "leased-kill-before-commit/after-kill-children.json",
        "leased-kill-before-commit/contend-ex-after.json",
        "leased-kill-before-commit/ro-reconcile.json",
        "leased-kill-before-commit/kill/parked.trace", "leased-kill-before-commit/kill/syscalls.txt",
        "leased-kill-before-commit/kill/stdout.txt", "leased-kill-before-commit/kill/stderr.txt",
        "leased-kill-before-commit/kill/tracee.status", "leased-kill-before-commit/kill/parked-fdinfo.txt",
        "leased-kill-before-commit/kill/contend-ex-during.json",
        "leased-kill-before-commit/kill/contend-sh-during.json",
    }
    has_journal = "leased-kill-before-commit/after-kill.journal" in paths
    if has_journal:
        expected_names.add("leased-kill-before-commit/after-kill.journal")
    need(set(paths) == expected_names, "exact artifact population mismatch")

    summary = load(root / "summary.json")
    need(summary["commit"] == head and summary["machine"] in ("x86_64", "aarch64") and
         summary["qualification"] == QUALIFICATION and len(summary["sqlite_source_id"]) > 32 and
         summary["strace"].startswith("strace -- version"), "summary identity")
    need(all(type(summary[k]) is type(v) and summary[k] == v for k, v in NONCLAIMS.items()), "nonclaims")
    mount_evidence((root / "fixture-mount-options.txt").read_text(),
                   (root / "fixture-effective-options.txt").read_text())
    cleanup = load(root / "cleanup.json")
    need(cleanup["unmounted"] is True and cleanup["mapper_removed"] is True and
         cleanup["loop_detached"] is True and "rw" in cleanup["unmount_options"], "cleanup")

    states = expected_states()
    rows = []

    # 1. leased-publish
    s1 = root / "leased-publish"
    need(inspect(s1 / "before.db") == states["after_setup"], "s1 before sql")
    need(inspect(s1 / "after.db") == states["after_publish"], "s1 after sql")
    pid, w1, ex_d, sh_d = _replay_parked(s1 / "publish", "leased-publish", False)
    _check_no_children(s1 / "after-publish-children.json")
    ex_post = load(s1 / "contend-ex-after.json")
    verify_contender(ex_post, "ex", True)
    re_exact = _replay_simple(s1 / "reconcile-exact", "reconcile-exact",
                              dict(status="HISTORICAL_COMMIT", sqlite_error=None, error_stage=None, config=CONFIG_RO),
                              ["lease-open", "lease-acquired", "entry", "returned", "lease-released"])
    re_changed = _replay_simple(s1 / "reconcile-changed", "reconcile-changed",
                                dict(status="BINDING_CONFLICT", sqlite_error=None, error_stage=None, config=CONFIG_RO),
                                ["lease-open", "lease-acquired", "entry", "returned", "lease-released"])
    rows.append(dict(scenario="leased-publish", pid=pid, witness=w1,
                     reconcile_exact=re_exact, reconcile_changed=re_changed,
                     contend_during=[ex_d, sh_d], contend_after=ex_post))

    # 2. lease-busy
    s2 = root / "lease-busy"
    need((s2 / "before.db").read_bytes() == (s2 / "after.db").read_bytes() and
         inspect(s2 / "after.db") == states["after_setup"], "s2 sql/bytes")
    w2 = _replay_simple(s2 / "worker", "lease-busy",
                        dict(status="UNKNOWN", lease_error="EAGAIN", sqlite_error=None, error_stage="lease", config=None),
                        ["lease-open", "lease-refused"])
    _check_no_children(s2 / "after-busy-children.json")
    rows.append(dict(scenario="lease-busy", witness=w2, db_unchanged=True))

    # 3. unleased-stale-fenced
    s3 = root / "unleased-stale-fenced"
    need((s3 / "before.db").read_bytes() == (s3 / "after.db").read_bytes() and
         inspect(s3 / "after.db") == states["after_activate_b"], "s3 sql/bytes")
    w3 = _replay_simple(s3 / "worker", "unleased-stale-fenced",
                        dict(status="STALE", sqlite_error=None, error_stage=None, config=CONFIG),
                        ["entry", "before-begin", "locked", "returned"])
    _check_no_children(s3 / "after-unleased-children.json")
    rows.append(dict(scenario="unleased-stale-fenced", witness=w3, db_unchanged=True))

    # 4. lease-gap-fenced
    s4 = root / "lease-gap-fenced"
    need((s4 / "before.db").read_bytes() == (s4 / "after.db").read_bytes() and
         inspect(s4 / "after.db") == states["after_gap_setup"], "s4 sql/bytes")
    w4 = _replay_simple(s4 / "worker", "lease-gap-fenced",
                        dict(status="STALE", sqlite_error=None, error_stage=None, config=CONFIG),
                        ["lease-open", "lease-acquired", "entry", "before-begin", "locked", "returned", "lease-released"])
    _check_no_children(s4 / "after-gap-children.json")
    rows.append(dict(scenario="lease-gap-fenced", witness=w4, db_unchanged=True))

    # 5. leased-kill-before-commit
    s5 = root / "leased-kill-before-commit"
    need((s5 / "before.db").read_bytes() == (s5 / "after-kill.db").read_bytes(), "s5 kill db bytes")
    need(inspect(s5 / "after-activate-b.db") == states["after_gap_setup"], "s5 final sql")
    pid, w5, ex_d, sh_d = _replay_parked(s5 / "kill", "leased-kill-before-commit", True)
    _check_no_children(s5 / "after-kill-children.json")
    ex_post = load(s5 / "contend-ex-after.json")
    verify_contender(ex_post, "ex", True)
    ro_reply = load(s5 / "ro-reconcile.json")
    need(ro_reply["status"] == "UNKNOWN" and ro_reply["sqlite_error"] is None, "s5 ro reconcile")
    rows.append(dict(scenario="leased-kill-before-commit", pid=pid, witness=w5,
                     contend_during=[ex_d, sh_d], contend_after=ex_post,
                     journal_present_after_kill=has_journal, ro_reconcile=ro_reply,
                     post_kill_activate_b=dict(status="ACTIVATED", sqlite_error=None, error_stage=None, config=CONFIG)))

    need(canonical(load(root / "results.json")) == canonical(rows), "results replay mismatch")
    print("SQLite native directory lease composition: 5/5 scenarios PASS; no production authority")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--output", required=True, type=Path)
    p.add_argument("--head", required=True)
    a = p.parse_args()
    audit(a.output, a.head)
