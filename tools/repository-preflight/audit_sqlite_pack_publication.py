"""Standalone replay auditor for SQLite immutable Pack publication composition."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

from audit_protected_ref_sqlite import inspect
from audit_sqlite_db_sync_eio import load
from sqlite_journal_sync_eio_oracle import mount_evidence
from sqlite_pack_publication_oracle import (
    SIZE, QUALIFICATION, SUITES, SCENARIOS, PACK_BYTES, NONCLAIMS, CONFIG, CONFIG_RO,
    canonical, need, expected_pub_states, verify_meta, verify_inspection,
    verify_build_complete, parse_pub_trace, qualify_pub_trace,
)


def _check_no_children(path):
    row = json.loads(path.read_bytes())
    need(row.get("no_children") is True and row.get("children") == [], f"orphan children: {path.name}")


def _dir_from_trace(raw):
    m = re.search(r'"--worker", "(/[^"]+)/resource\.db", "', raw)
    need(m is not None, "missing worker db path in trace")
    return m[1]


def _replay_worker(folder, mode, expected_reply, expected_marks):
    raw = (folder / "syscalls.txt").read_text(encoding="ascii")
    events = parse_pub_trace(raw, _dir_from_trace(raw), mode)
    witness = qualify_pub_trace(events, mode)
    exp_std = (b"".join(("CS_MARK:" + m + "\n").encode("ascii") for m in expected_marks)
               + canonical(dict(mode=mode, reply=expected_reply)) + b"\n")
    need((folder / "stdout.txt").read_bytes() == exp_std and (folder / "stderr.txt").read_bytes() == b"",
         f"{mode} stdout/stderr")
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
    for suite in SUITES:
        expected_names.update({
            f"{suite}-source.pack", f"{suite}-fixture.stdout", f"{suite}-fixture.stderr",
        })
        for scenario in SCENARIOS:
            base = f"{suite}/{scenario}"
            expected_names.update({
                f"{base}/gA.meta.json", f"{base}/before.db", f"{base}/after.db",
                f"{base}/after-worker-children.json",
                f"{base}/worker/syscalls.txt", f"{base}/worker/stdout.txt", f"{base}/worker/stderr.txt",
            })
            if scenario != "reject-missing-pack":
                expected_names.update({
                    f"{base}/build-pack.stdout", f"{base}/build-pack.stderr",
                    f"{base}/worker/inspect.json",
                })
            if scenario == "publish-verified":
                expected_names.update({
                    f"{base}/pinned-read/syscalls.txt", f"{base}/pinned-read/stdout.txt",
                    f"{base}/pinned-read/stderr.txt", f"{base}/pinned-read/inspect.json",
                    f"{base}/reconcile-exact.json", f"{base}/reconcile-changed.json",
                })
            if scenario == "stale-owner-after-pack-verified":
                expected_names.add(f"{base}/orphan-pack.json")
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

    states = expected_pub_states()
    rows = []
    for suite in SUITES:
        fx = json.loads((root / f"{suite}-fixture.stdout").read_bytes())
        sp = (root / f"{suite}-source.pack").read_bytes()
        need(len(sp) == PACK_BYTES and sha256(sp).hexdigest() == fx["sha256"] and fx["suite"] == suite,
             f"{suite} fixture")
        for scenario in SCENARIOS:
            f = root / suite / scenario
            meta = load(f / "gA.meta.json")
            exp_meta_digest = fx["sha256"]
            if scenario == "reject-digest-mismatch":
                exp_meta_digest = ("0" if exp_meta_digest[0] != "0" else "1") + exp_meta_digest[1:]
            verify_meta(meta, suite, exp_meta_digest, fx["pack_id"])
            if scenario != "reject-missing-pack":
                built = json.loads((f / "build-pack.stdout").read_bytes())
                verify_build_complete(built, fx["sha256"])
            _check_no_children(f / "after-worker-children.json")
            before = (f / "before.db").read_bytes()
            after = (f / "after.db").read_bytes()

            if scenario == "publish-verified":
                w = _replay_worker(
                    f / "worker", scenario,
                    dict(prepare=dict(status="PREPARED", sqlite_error=None, error_stage=None, config=CONFIG),
                         publish=dict(status="MODEL_COMMITTED", sqlite_error=None, error_stage=None, config=CONFIG)),
                    ["lease-open", "lease-acquired", "pack-verified",
                     "prepare-entry", "before-begin", "locked", "before-commit", "after-commit", "prepare-returned",
                     "publish-entry", "before-begin", "locked", "after-ref", "after-record",
                     "before-commit", "after-commit", "publish-returned", "lease-released"],
                )
                verify_inspection(load(f / "worker/inspect.json"), True, fx["sha256"], fx["sha256"])
                need(inspect(f / "after.db") == states["after_publish"], "publish sql")
                rw = _replay_worker(
                    f / "pinned-read", "pinned-read",
                    dict(status="PINNED_OK", ref="gA", revision=1, owner="A", epoch=1, pack_digest=fx["sha256"]),
                    ["lease-open", "lease-acquired", "read-entry", "pack-verified", "read-returned", "lease-released"],
                )
                verify_inspection(load(f / "pinned-read/inspect.json"), True, fx["sha256"], fx["sha256"])
                re_e = load(f / "reconcile-exact.json")
                re_c = load(f / "reconcile-changed.json")
                need(re_e["status"] == "HISTORICAL_COMMIT" and re_c["status"] == "BINDING_CONFLICT", "reconcile")
                rows.append(dict(suite=suite, scenario=scenario, witness=w, pinned_read=rw,
                                 reconcile_exact=re_e["status"], reconcile_changed=re_c["status"]))
            elif scenario == "reject-missing-pack":
                w = _replay_worker(f / "worker", scenario,
                                   dict(status="REJECTED_PACK_MISSING", sqlite_error=None, error_stage="verify"),
                                   ["lease-open", "lease-acquired", "rejected", "lease-released"])
                need(before == after and inspect(f / "after.db") == states["after_activate_a"], "missing db")
                rows.append(dict(suite=suite, scenario=scenario, witness=w, db_unchanged=True))
            elif scenario == "reject-corrupt-pack":
                w = _replay_worker(f / "worker", scenario,
                                   dict(status="REJECTED_PACK_INVALID", sqlite_error=None, error_stage="verify"),
                                   ["lease-open", "lease-acquired", "rejected", "lease-released"])
                verify_inspection(load(f / "worker/inspect.json"), False, fx["sha256"])
                need(before == after and inspect(f / "after.db") == states["after_activate_a"], "corrupt db")
                rows.append(dict(suite=suite, scenario=scenario, witness=w, db_unchanged=True))
            elif scenario == "reject-digest-mismatch":
                w = _replay_worker(f / "worker", scenario,
                                   dict(status="REJECTED_BINDING_MISMATCH", sqlite_error=None, error_stage="verify"),
                                   ["lease-open", "lease-acquired", "rejected", "lease-released"])
                verify_inspection(load(f / "worker/inspect.json"), True, fx["sha256"], fx["sha256"])
                need(before == after and inspect(f / "after.db") == states["after_activate_a"], "mismatch db")
                rows.append(dict(suite=suite, scenario=scenario, witness=w, db_unchanged=True))
            else:
                w = _replay_worker(f / "worker", scenario,
                                   dict(status="STALE", sqlite_error=None, error_stage=None, config=CONFIG),
                                   ["lease-open", "lease-acquired", "pack-verified",
                                    "publish-entry", "before-begin", "locked", "publish-returned", "lease-released"])
                verify_inspection(load(f / "worker/inspect.json"), True, fx["sha256"], fx["sha256"])
                need(before == after and inspect(f / "after.db") == states["after_gap_setup"], "stale db")
                orphan = load(f / "orphan-pack.json")
                need(orphan == dict(bytes=PACK_BYTES, sha256=fx["sha256"]), "orphan pack")
                rows.append(dict(suite=suite, scenario=scenario, witness=w, db_unchanged=True,
                                 orphan_pack_sha256=orphan["sha256"]))

    need(len(rows) == 10 and canonical(load(root / "results.json")) == canonical(rows), "results replay")
    print("SQLite immutable Pack publication composition: 10/10 cases PASS; no production authority")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--output", required=True, type=Path)
    p.add_argument("--head", required=True)
    a = p.parse_args()
    audit(a.output, a.head)
