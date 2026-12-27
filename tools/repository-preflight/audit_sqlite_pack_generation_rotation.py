"""Standalone replay auditor for SQLite immutable Pack generation rotation."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

from audit_protected_ref_sqlite import inspect
from audit_sqlite_db_sync_eio import load
from sqlite_journal_sync_eio_oracle import mount_evidence
from sqlite_pack_publication_oracle import (
    SUITES, PACK_BYTES, CONFIG, verify_inspection, verify_build_complete,
)
from sqlite_pack_generation_rotation_oracle import (
    QUALIFICATION, SCENARIOS, MARKS, NONCLAIMS,
    canonical, need, expected_rot_states, verify_gen_meta,
    verify_shared_fdinfo, verify_exclusive_fdinfo, verify_contender,
    parse_rot_trace, qualify_rot_trace,
)

SIZE = 16 * 1024 * 1024


def _check_no_children(path):
    row = json.loads(path.read_bytes())
    need(row.get("no_children") is True and row.get("children") == [], f"orphan children: {path.name}")


def _dir_from_trace(raw):
    m = re.search(r'"--worker", "(/[^"]+)/resource\.db", "', raw)
    need(m is not None, "missing worker db path in trace")
    return m[1]


def _replay_normal(folder, mode, expected_sha, expected_reply):
    raw = (folder / "syscalls.txt").read_text(encoding="ascii")
    ev = parse_rot_trace(raw, _dir_from_trace(raw), mode)
    w = qualify_rot_trace(ev, mode)
    exp_std = (b"".join(("CS_MARK:" + m + "\n").encode("ascii") for m in MARKS[mode]) +
               canonical(dict(mode=mode, reply=expected_reply)) + b"\n")
    need((folder / "stdout.txt").read_bytes() == exp_std and (folder / "stderr.txt").read_bytes() == b"",
         f"{mode} stdout/stderr mismatch")
    if mode != "blocked-writer":
        verify_inspection(load(folder / "inspect.json"), True, expected_sha, expected_sha)
    return w


def _replay_parked_reader(folder, expected_sha):
    raw = (folder / "syscalls.txt").read_text(encoding="ascii")
    parked_raw = (folder / "parked.trace").read_text(encoding="ascii")
    need(raw.startswith(parked_raw), "pinned-read-park prefix drift")
    directory = _dir_from_trace(raw)
    pe = parse_rot_trace(parked_raw, directory, "pinned-read-park", partial=True)
    ev = parse_rot_trace(raw, directory, "pinned-read-park")
    w = qualify_rot_trace(ev, "pinned-read-park", parked=pe)
    verify_shared_fdinfo((folder / "parked-fdinfo.txt").read_text(encoding="utf-8"))
    sh_d = load(folder / "contend-sh-during.json")
    verify_contender(sh_d, "sh", True)
    exp_reply = dict(status="PINNED_OK", ref="gA", revision=1, owner="A", epoch=1, pack_digest=expected_sha)
    exp_std = (b"".join(("CS_MARK:" + m + "\n").encode("ascii") for m in MARKS["pinned-read-park"]) +
               canonical(dict(mode="pinned-read-park", reply=exp_reply)) + b"\n")
    need((folder / "stdout.txt").read_bytes() == exp_std and (folder / "stderr.txt").read_bytes() == b"",
         "pinned-read-park stdout/stderr mismatch")
    verify_inspection(load(folder / "inspect.json"), True, expected_sha, expected_sha)
    return w, sh_d


def _replay_cut(folder, expected_sha):
    raw = (folder / "syscalls.txt").read_text(encoding="ascii")
    parked_raw = (folder / "parked.trace").read_text(encoding="ascii")
    need(raw.startswith(parked_raw), "cut prefix drift")
    directory = _dir_from_trace(raw)
    pe = parse_rot_trace(parked_raw, directory, "cut-before-gB-commit", partial=True)
    ev = parse_rot_trace(raw, directory, "cut-before-gB-commit", killed=True)
    w = qualify_rot_trace(ev, "cut-before-gB-commit", parked=pe)
    verify_exclusive_fdinfo((folder / "parked-fdinfo.txt").read_text(encoding="utf-8"))
    ex_d = load(folder / "contend-ex-during.json")
    sh_d = load(folder / "contend-sh-during.json")
    verify_contender(ex_d, "ex", False)
    verify_contender(sh_d, "sh", False)
    exp_std = b"".join(("CS_MARK:" + m + "\n").encode("ascii") for m in MARKS["cut-before-gB-commit"])
    need((folder / "stdout.txt").read_bytes() == exp_std and (folder / "stderr.txt").read_bytes() == b"",
         "cut stdout/stderr mismatch")
    verify_inspection(load(folder / "inspect.json"), True, expected_sha, expected_sha)
    return w, [ex_d, sh_d]


def _check_retained(folder, label, expected_sha):
    row = load(folder / f"retained-{label}-pack.json")
    need(row == dict(bytes=PACK_BYTES, sha256=expected_sha), f"retained {label} pack")
    verify_inspection(load(folder / f"post-inspect-{label}.json"), True, expected_sha, expected_sha)
    return row["sha256"]


def _worker_files(prefix):
    return {
        f"{prefix}/syscalls.txt", f"{prefix}/stdout.txt",
        f"{prefix}/stderr.txt", f"{prefix}/inspect.json",
    }


def audit(root, head):
    paths = {p.relative_to(root).as_posix(): p for p in root.rglob("*") if p.is_file() and p.name != "sha256.txt"}
    need(all(not p.is_symlink() and p.stat().st_size <= SIZE for p in paths.values()), "artifact cap/type")
    manifest = "".join(sha256(p.read_bytes()).hexdigest() + "  " + n + "\n" for n, p in sorted(paths.items()))
    need((root / "sha256.txt").read_bytes() == manifest.encode("ascii"), "sha256.txt mismatch")

    expected_names = {
        "summary.json", "results.json", "cleanup.json", "build.log",
        "fixture-mount-options.txt", "fixture-effective-options.txt",
    }
    optional_journals = set()
    for suite in SUITES:
        for gen in ("gA", "gB"):
            expected_names.update({
                f"{suite}-{gen}-source.pack", f"{suite}-{gen}-fixture.stdout", f"{suite}-{gen}-fixture.stderr",
            })
        for sc in SCENARIOS:
            b = f"{suite}/{sc}"
            expected_names.update({
                f"{b}/gA.meta.json", f"{b}/gB.meta.json",
                f"{b}/build-gA.stdout", f"{b}/build-gA.stderr",
                f"{b}/build-gB.stdout", f"{b}/build-gB.stderr",
                f"{b}/before.db", f"{b}/after.db",
                f"{b}/retained-gA-pack.json", f"{b}/post-inspect-gA.json",
                f"{b}/retained-gB-pack.json", f"{b}/post-inspect-gB.json",
                f"{b}/after-case-children.json",
            })
            if sc == "pinned-reader-blocks-rotation":
                expected_names.update(_worker_files(f"{b}/pinned-reader"))
                expected_names.update({
                    f"{b}/pinned-reader/parked.trace", f"{b}/pinned-reader/tracee.status",
                    f"{b}/pinned-reader/parked-fdinfo.txt", f"{b}/pinned-reader/contend-sh-during.json",
                    f"{b}/blocked-writer/syscalls.txt", f"{b}/blocked-writer/stdout.txt",
                    f"{b}/blocked-writer/stderr.txt",
                    f"{b}/contend-ex-after.json",
                    f"{b}/reconcile-opA-exact.json", f"{b}/reconcile-opA-changed.json",
                    f"{b}/reconcile-opB-exact.json", f"{b}/reconcile-opB-changed.json",
                })
                expected_names.update(_worker_files(f"{b}/rotate"))
                expected_names.update(_worker_files(f"{b}/pinned-read-gB"))
            elif sc == "cross-epoch-rotation-after-takeover":
                expected_names.update({
                    f"{b}/after-takeover.db", f"{b}/after-stale.db",
                    f"{b}/reconcile-opA-exact.json", f"{b}/reconcile-opA-changed.json",
                    f"{b}/reconcile-opB-exact.json", f"{b}/reconcile-opB-changed.json",
                })
                expected_names.update(_worker_files(f"{b}/stale-A"))
                expected_names.update(_worker_files(f"{b}/owner-B-rotate"))
                expected_names.update(_worker_files(f"{b}/pinned-read-gB"))
            elif sc == "conflict-and-reuse-guards":
                expected_names.add(f"{b}/after-prep.db")
                expected_names.update(_worker_files(f"{b}/guard-conflict"))
                expected_names.update(_worker_files(f"{b}/guard-reuse"))
                expected_names.update(_worker_files(f"{b}/guard-reconcile-required"))
            else:
                expected_names.update({
                    f"{b}/after-prep.db", f"{b}/after-kill-children.json", f"{b}/contend-ex-after.json",
                    f"{b}/worker/parked.trace", f"{b}/worker/tracee.status",
                    f"{b}/worker/parked-fdinfo.txt",
                    f"{b}/worker/contend-ex-during.json", f"{b}/worker/contend-sh-during.json",
                    f"{b}/reconcile-opA-exact.json", f"{b}/reconcile-opB-exact.json",
                })
                expected_names.update(_worker_files(f"{b}/worker"))
                expected_names.update(_worker_files(f"{b}/pinned-read-gA"))
                optional_journals.add(f"{b}/after-kill.journal")
    actual = set(paths)
    need(expected_names <= actual and (actual - expected_names) <= optional_journals,
         f"exact artifact population mismatch extra={actual-expected_names} missing={expected_names-actual}")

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

    states = expected_rot_states()
    results = load(root / "results.json")
    need(isinstance(results, list) and len(results) == 8, "results count")
    replayed = []
    idx = 0
    for suite in SUITES:
        fx_a = json.loads((root / f"{suite}-gA-fixture.stdout").read_bytes())
        sp_a = (root / f"{suite}-gA-source.pack").read_bytes()
        fx_b = json.loads((root / f"{suite}-gB-fixture.stdout").read_bytes())
        sp_b = (root / f"{suite}-gB-source.pack").read_bytes()
        need(len(sp_a) == PACK_BYTES and sha256(sp_a).hexdigest() == fx_a["sha256"] and fx_a["suite"] == suite,
             f"{suite} gA fixture")
        need(len(sp_b) == PACK_BYTES and sha256(sp_b).hexdigest() == fx_b["sha256"] and fx_b["suite"] == suite,
             f"{suite} gB fixture")
        need(fx_a["pack_id"] != fx_b["pack_id"] and fx_a["sha256"] != fx_b["sha256"],
             f"{suite} gA/gB not distinct")
        for sc in SCENARIOS:
            f = root / suite / sc
            row_in = results[idx]
            idx += 1
            verify_gen_meta(load(f / "gA.meta.json"), "gA", suite, fx_a["sha256"], fx_a["pack_id"])
            verify_gen_meta(load(f / "gB.meta.json"), "gB", suite, fx_b["sha256"], fx_b["pack_id"])
            verify_build_complete(json.loads((f / "build-gA.stdout").read_bytes()), fx_a["sha256"])
            verify_build_complete(json.loads((f / "build-gB.stdout").read_bytes()), fx_b["sha256"])
            sha_a = _check_retained(f, "gA", fx_a["sha256"])
            sha_b = _check_retained(f, "gB", fx_b["sha256"])
            _check_no_children(f / "after-case-children.json")
            before = (f / "before.db").read_bytes()
            after = (f / "after.db").read_bytes()
            need(inspect(f / "before.db") == states["after_gA"], "before sql")

            if sc == "pinned-reader-blocks-rotation":
                pr, sh_d = _replay_parked_reader(f / "pinned-reader", fx_a["sha256"])
                blocked = _replay_normal(f / "blocked-writer", "blocked-writer", None,
                                         dict(status="LEASE_BUSY", errno=11, opened_db=False))
                ex_after = load(f / "contend-ex-after.json")
                verify_contender(ex_after, "ex", True)
                rot = _replay_normal(f / "rotate", "rotate-gB", fx_b["sha256"],
                                     dict(status="MODEL_COMMITTED", sqlite_error=None, error_stage=None, config=CONFIG))
                need(inspect(f / "after.db") == states["after_gB_A"], "after gB A sql")
                pgb = _replay_normal(f / "pinned-read-gB", "pinned-read-gB", fx_b["sha256"],
                                     dict(status="PINNED_OK", ref="gB", revision=2, owner="A", epoch=1, pack_digest=fx_b["sha256"]))
                ra_e, ra_c = load(f / "reconcile-opA-exact.json")["status"], load(f / "reconcile-opA-changed.json")["status"]
                rb_e, rb_c = load(f / "reconcile-opB-exact.json")["status"], load(f / "reconcile-opB-changed.json")["status"]
                need((ra_e, ra_c, rb_e, rb_c) == ("HISTORICAL_COMMIT", "BINDING_CONFLICT", "HISTORICAL_COMMIT", "BINDING_CONFLICT"),
                     "pinned-reader reconcile")
                replayed.append(dict(suite=suite, scenario=sc, pinned_reader=pr, contend_sh_during=sh_d,
                                     blocked_writer=blocked, contend_ex_after=ex_after, rotate=rot, pinned_gB=pgb,
                                     reconcile=dict(opA_exact=ra_e, opA_changed=ra_c, opB_exact=rb_e, opB_changed=rb_c),
                                     retained_gA_sha256=sha_a, retained_gB_sha256=sha_b))
            elif sc == "cross-epoch-rotation-after-takeover":
                takeover = (f / "after-takeover.db").read_bytes()
                need((f / "after-stale.db").read_bytes() == takeover and
                     inspect(f / "after-takeover.db") == states["after_takeover_B"], "takeover sql")
                stale = _replay_normal(f / "stale-A", "stale-A-rotate", fx_b["sha256"],
                                       dict(status="STALE", sqlite_error=None, error_stage=None, config=CONFIG))
                rot = _replay_normal(f / "owner-B-rotate", "owner-B-rotate", fx_b["sha256"],
                                     dict(status="MODEL_COMMITTED", sqlite_error=None, error_stage=None, config=CONFIG))
                need(inspect(f / "after.db") == states["after_gB_B"], "after gB B sql")
                pgb = _replay_normal(f / "pinned-read-gB", "pinned-read-gB", fx_b["sha256"],
                                     dict(status="PINNED_OK", ref="gB", revision=2, owner="B", epoch=2, pack_digest=fx_b["sha256"]))
                ra_e, ra_c = load(f / "reconcile-opA-exact.json")["status"], load(f / "reconcile-opA-changed.json")["status"]
                rb_e, rb_c = load(f / "reconcile-opB-exact.json")["status"], load(f / "reconcile-opB-changed.json")["status"]
                need((ra_e, ra_c, rb_e, rb_c) == ("HISTORICAL_COMMIT", "BINDING_CONFLICT", "HISTORICAL_COMMIT", "BINDING_CONFLICT"),
                     "cross-epoch reconcile")
                replayed.append(dict(suite=suite, scenario=sc, stale_A=stale, owner_B_rotate=rot, pinned_gB=pgb,
                                     reconcile=dict(opA_exact=ra_e, opA_changed=ra_c, opB_exact=rb_e, opB_changed=rb_c),
                                     retained_gA_sha256=sha_a, retained_gB_sha256=sha_b))
            elif sc == "conflict-and-reuse-guards":
                prep = (f / "after-prep.db").read_bytes()
                need(after == prep and inspect(f / "after.db") == states["after_gA_prep_gB"], "guards sql")
                gc = _replay_normal(f / "guard-conflict", "guard-conflict", fx_b["sha256"],
                                    dict(status="CONFLICT", sqlite_error=None, error_stage=None, config=CONFIG))
                gr = _replay_normal(f / "guard-reuse", "guard-reuse", fx_a["sha256"],
                                    dict(status="INCOMPLETE_OR_REUSED", sqlite_error=None, error_stage=None, config=CONFIG))
                gq = _replay_normal(f / "guard-reconcile-required", "guard-reconcile-required", fx_b["sha256"],
                                    dict(status="RECONCILE_REQUIRED", sqlite_error=None, error_stage=None, config=CONFIG))
                replayed.append(dict(suite=suite, scenario=sc, guard_conflict=gc, guard_reuse=gr,
                                     guard_reconcile_required=gq, retained_gA_sha256=sha_a, retained_gB_sha256=sha_b))
            else:
                prep = (f / "after-prep.db").read_bytes()
                need(after == prep and inspect(f / "after.db") == states["after_gA_prep_gB"], "cut sql")
                _check_no_children(f / "after-kill-children.json")
                ex_after = load(f / "contend-ex-after.json")
                verify_contender(ex_after, "ex", True)
                cut_w, during = _replay_cut(f / "worker", fx_b["sha256"])
                jp = (f / "after-kill.journal").is_file()
                pga = _replay_normal(f / "pinned-read-gA", "pinned-read-gA", fx_a["sha256"],
                                     dict(status="PINNED_OK", ref="gA", revision=1, owner="A", epoch=1, pack_digest=fx_a["sha256"]))
                ra_e = load(f / "reconcile-opA-exact.json")["status"]
                rb_u = load(f / "reconcile-opB-exact.json")["status"]
                need((ra_e, rb_u) == ("HISTORICAL_COMMIT", "UNKNOWN"), "cut reconcile")
                replayed.append(dict(suite=suite, scenario=sc, pid=row_in["pid"], witness=cut_w,
                                     contend_during=during, contend_after=ex_after,
                                     journal_present_after_kill=jp, pinned_gA=pga,
                                     reconcile=dict(opA_exact=ra_e, opB_exact=rb_u),
                                     retained_gA_sha256=sha_a, retained_gB_sha256=sha_b))

    need(canonical(results) == canonical(replayed), "results replay mismatch")
    print("SQLite immutable Pack generation rotation: 8/8 cases PASS; no production authority")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--output", required=True, type=Path)
    p.add_argument("--head", required=True)
    a = p.parse_args()
    audit(a.output, a.head)
