"""Standalone replay auditor for SQLite immutable Pack publication process cuts."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

from audit_protected_ref_sqlite import inspect
from audit_sqlite_db_sync_eio import load
from sqlite_journal_sync_eio_oracle import mount_evidence
from sqlite_pack_publication_cuts_oracle import (
    SIZE, QUALIFICATION, SUITES, SCENARIOS, PARK_MARKS, PACK_BYTES, NONCLAIMS, CONFIG,
    canonical, need, expected_pub_states, verify_meta, verify_inspection,
    verify_build_complete, verify_fdinfo, verify_contender,
    parse_cuts_trace, qualify_cuts_trace,
)


def _check_no_children(path):
    row = json.loads(path.read_bytes())
    need(row.get("no_children") is True and row.get("children") == [], f"orphan children: {path.name}")


def _dir_from_trace(raw):
    m = re.search(r'"--worker", "(/[^"]+)/resource\.db", "', raw)
    need(m is not None, "missing worker db path in trace")
    return m[1]


def _replay_killed_worker(folder, mode, expected_sha256):
    raw = (folder / "syscalls.txt").read_text(encoding="ascii")
    parked_raw = (folder / "parked.trace").read_text(encoding="ascii")
    need(raw.startswith(parked_raw), f"{mode} parked prefix drift")
    directory = _dir_from_trace(raw)
    parked_events = parse_cuts_trace(parked_raw, directory, mode, partial=True)
    events = parse_cuts_trace(raw, directory, mode, killed=True)
    witness = qualify_cuts_trace(events, mode, parked=parked_events)
    verify_fdinfo((folder / "parked-fdinfo.txt").read_text(encoding="utf-8"))
    ex_d = load(folder / "contend-ex-during.json")
    sh_d = load(folder / "contend-sh-during.json")
    verify_contender(ex_d, "ex", False)
    verify_contender(sh_d, "sh", False)
    exp_std = b"".join(("CS_MARK:" + m + "\n").encode("ascii") for m in PARK_MARKS[mode])
    need((folder / "stdout.txt").read_bytes() == exp_std and (folder / "stderr.txt").read_bytes() == b"",
         f"{mode} killed stdout/stderr mismatch")
    verify_inspection(load(folder / "inspect.json"), True, expected_sha256, expected_sha256)
    return witness, [ex_d, sh_d]


def _replay_normal_worker(folder, mode, expected_sha256, expected_reply, expected_marks):
    raw = (folder / "syscalls.txt").read_text(encoding="ascii")
    events = parse_cuts_trace(raw, _dir_from_trace(raw), mode)
    witness = qualify_cuts_trace(events, mode)
    exp_std = (b"".join(("CS_MARK:" + m + "\n").encode("ascii") for m in expected_marks)
               + canonical(dict(mode=mode, reply=expected_reply)) + b"\n")
    need((folder / "stdout.txt").read_bytes() == exp_std and (folder / "stderr.txt").read_bytes() == b"",
         f"{mode} stdout/stderr mismatch")
    verify_inspection(load(folder / "inspect.json"), True, expected_sha256, expected_sha256)
    return witness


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
        expected_names.update({
            f"{suite}-source.pack", f"{suite}-fixture.stdout", f"{suite}-fixture.stderr",
        })
        for scenario in SCENARIOS:
            base = f"{suite}/{scenario}"
            expected_names.update({
                f"{base}/gA.meta.json", f"{base}/build-pack.stdout", f"{base}/build-pack.stderr",
                f"{base}/before.db", f"{base}/after.db",
                f"{base}/after-kill-children.json", f"{base}/contend-ex-after.json",
                f"{base}/worker/syscalls.txt", f"{base}/worker/parked.trace",
                f"{base}/worker/tracee.status", f"{base}/worker/parked-fdinfo.txt",
                f"{base}/worker/contend-ex-during.json", f"{base}/worker/contend-sh-during.json",
                f"{base}/worker/stdout.txt", f"{base}/worker/stderr.txt",
                f"{base}/worker/inspect.json",
            })
            if scenario in ("cut-before-prepare-commit", "cut-before-publish-commit"):
                expected_names.update({
                    f"{base}/ro-reconcile.json", f"{base}/orphan-pack.json", f"{base}/post-inspect.json",
                })
                optional_journals.add(f"{base}/after-kill.journal")
            elif scenario == "cut-after-publish-before-ack":
                expected_names.update({
                    f"{base}/pinned-read/syscalls.txt", f"{base}/pinned-read/stdout.txt",
                    f"{base}/pinned-read/stderr.txt", f"{base}/pinned-read/inspect.json",
                    f"{base}/reconcile-exact.json", f"{base}/reconcile-changed.json",
                })
            else:
                expected_names.update({
                    f"{base}/after-kill.db", f"{base}/after-takeover.db",
                    f"{base}/retry/syscalls.txt", f"{base}/retry/stdout.txt",
                    f"{base}/retry/stderr.txt", f"{base}/retry/inspect.json",
                    f"{base}/after-retry-children.json",
                    f"{base}/ro-reconcile.json", f"{base}/orphan-pack.json", f"{base}/post-inspect.json",
                })
                optional_journals.add(f"{base}/after-kill.journal")
    actual = set(paths)
    need(expected_names <= actual and (actual - expected_names) <= optional_journals,
         "exact artifact population mismatch")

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

    states = expected_pub_states()
    results = load(root / "results.json")
    need(isinstance(results, list) and len(results) == 8, "results count")
    replayed = []
    idx = 0
    for suite in SUITES:
        fx = json.loads((root / f"{suite}-fixture.stdout").read_bytes())
        sp = (root / f"{suite}-source.pack").read_bytes()
        need(len(sp) == PACK_BYTES and sha256(sp).hexdigest() == fx["sha256"] and fx["suite"] == suite,
             f"{suite} fixture")
        for scenario in SCENARIOS:
            f = root / suite / scenario
            row_in = results[idx]
            idx += 1
            verify_meta(load(f / "gA.meta.json"), suite, fx["sha256"], fx["pack_id"])
            verify_build_complete(json.loads((f / "build-pack.stdout").read_bytes()), fx["sha256"])
            _check_no_children(f / "after-kill-children.json")
            ex_post = load(f / "contend-ex-after.json")
            verify_contender(ex_post, "ex", True)
            w, during = _replay_killed_worker(f / "worker", scenario, fx["sha256"])
            before = (f / "before.db").read_bytes()
            after = (f / "after.db").read_bytes()
            j_present = (f / "after-kill.journal").is_file()

            if scenario == "cut-before-prepare-commit":
                need(before == after and inspect(f / "after.db") == states["after_activate_a"], "prepare-cut sql")
                ro = load(f / "ro-reconcile.json")
                need(ro["status"] == "UNKNOWN" and ro["sqlite_error"] is None, "prepare-cut ro reconcile")
                orphan = load(f / "orphan-pack.json")
                need(orphan == dict(bytes=PACK_BYTES, sha256=fx["sha256"]), "prepare-cut orphan")
                verify_inspection(load(f / "post-inspect.json"), True, fx["sha256"], fx["sha256"])
                replayed.append(dict(suite=suite, scenario=scenario, pid=row_in["pid"], witness=w,
                                     contend_during=during, contend_after=ex_post,
                                     journal_present_after_kill=j_present,
                                     ro_reconcile=ro["status"], orphan_pack_sha256=orphan["sha256"]))
            elif scenario == "cut-before-publish-commit":
                need(before == after and inspect(f / "after.db") == states["after_setup"], "publish-cut sql")
                ro = load(f / "ro-reconcile.json")
                need(ro["status"] == "UNKNOWN" and ro["sqlite_error"] is None, "publish-cut ro reconcile")
                orphan = load(f / "orphan-pack.json")
                need(orphan == dict(bytes=PACK_BYTES, sha256=fx["sha256"]), "publish-cut orphan")
                verify_inspection(load(f / "post-inspect.json"), True, fx["sha256"], fx["sha256"])
                replayed.append(dict(suite=suite, scenario=scenario, pid=row_in["pid"], witness=w,
                                     contend_during=during, contend_after=ex_post,
                                     journal_present_after_kill=j_present,
                                     ro_reconcile=ro["status"], orphan_pack_sha256=orphan["sha256"]))
            elif scenario == "cut-after-publish-before-ack":
                need(not j_present and inspect(f / "after.db") == states["after_publish"], "post-commit sql")
                rw = _replay_normal_worker(
                    f / "pinned-read", "pinned-read", fx["sha256"],
                    dict(status="PINNED_OK", ref="gA", revision=1, owner="A", epoch=1, pack_digest=fx["sha256"]),
                    ["lease-open", "lease-acquired", "read-entry", "pack-verified", "read-returned", "lease-released"],
                )
                re_e = load(f / "reconcile-exact.json")
                re_c = load(f / "reconcile-changed.json")
                need(re_e["status"] == "HISTORICAL_COMMIT" and re_c["status"] == "BINDING_CONFLICT",
                     "post-commit reconcile")
                replayed.append(dict(suite=suite, scenario=scenario, pid=row_in["pid"], witness=w,
                                     contend_during=during, contend_after=ex_post,
                                     journal_present_after_kill=False, pinned_read=rw,
                                     reconcile_exact=re_e["status"], reconcile_changed=re_c["status"]))
            else:
                after_kill = (f / "after-kill.db").read_bytes()
                after_takeover = (f / "after-takeover.db").read_bytes()
                need(after_kill == before and after_takeover == after and
                     inspect(f / "after.db") == states["after_gap_setup"], "takeover sql")
                retry = _replay_normal_worker(
                    f / "retry", "stale-retry", fx["sha256"],
                    dict(status="STALE", sqlite_error=None, error_stage=None, config=CONFIG),
                    ["lease-open", "lease-acquired", "pack-verified", "publish-entry",
                     "before-begin", "locked", "publish-returned", "lease-released"],
                )
                _check_no_children(f / "after-retry-children.json")
                ro = load(f / "ro-reconcile.json")
                need(ro["status"] == "UNKNOWN" and ro["sqlite_error"] is None, "takeover ro reconcile")
                orphan = load(f / "orphan-pack.json")
                need(orphan == dict(bytes=PACK_BYTES, sha256=fx["sha256"]), "takeover orphan")
                verify_inspection(load(f / "post-inspect.json"), True, fx["sha256"], fx["sha256"])
                replayed.append(dict(suite=suite, scenario=scenario, pid=row_in["pid"], witness=w,
                                     contend_during=during, contend_after=ex_post,
                                     journal_present_after_kill=j_present,
                                     takeover_status="ACTIVATED", retry_witness=retry,
                                     ro_reconcile=ro["status"], orphan_pack_sha256=orphan["sha256"]))

    need(canonical(results) == canonical(replayed), "results replay mismatch")
    print("SQLite immutable Pack publication process cuts: 8/8 cases PASS; no production authority")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--output", required=True, type=Path)
    p.add_argument("--head", required=True)
    a = p.parse_args()
    audit(a.output, a.head)
