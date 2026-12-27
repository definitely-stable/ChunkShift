"""Standalone replay auditor for SQLite immutable Pack EIO and clone recovery."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

from audit_protected_ref_sqlite import inspect
from audit_sqlite_db_sync_eio import load
from sqlite_db_sync_eio_oracle import SIZE, CONFIG, extent
from sqlite_pack_publication_oracle import (
    SUITES, PACK_BYTES, expected_pub_states, verify_meta, verify_inspection, verify_build_complete,
)
from sqlite_pack_eio_recovery_oracle import (
    QUALIFICATION, LANES, PARK_MARKS, NONCLAIMS, canonical, need, phases,
    expected_reconcile_reply, parse_multi_fiemap, assert_disjoint_from_block,
    verify_remount_record, verify_fdinfo, verify_contender,
    parse_eio_trace, qualify_eio_trace,
)


def _dir_from_trace(raw):
    m = re.search(r'"--worker", "(/[^"]+)/resource\.db", "', raw)
    need(m is not None, "missing worker db path in trace")
    return m[1]


def _replay_normal(folder, mode, expected_sha, expected_reply, expected_marks, *, hot=False):
    raw = (folder / "syscalls.txt").read_text(encoding="ascii")
    ev = parse_eio_trace(raw, _dir_from_trace(raw), mode)
    w = qualify_eio_trace(ev, mode, hot=hot)
    exp_std = (b"".join(("CS_MARK:" + m + "\n").encode("ascii") for m in expected_marks) +
               canonical(dict(mode=mode, reply=expected_reply)) + b"\n")
    need((folder / "stdout.txt").read_bytes() == exp_std and (folder / "stderr.txt").read_bytes() == b"",
         f"{mode} stdout/stderr mismatch")
    if mode == "pinned-read":
        verify_inspection(load(folder / "inspect.json"), True, expected_sha, expected_sha)
    return w


def audit(root, head):
    paths = {p.relative_to(root).as_posix(): p for p in root.rglob("*") if p.is_file() and p.name != "sha256.txt"}
    need(all(not p.is_symlink() and p.stat().st_size <= SIZE for p in paths.values()), "artifact cap/type")
    manifest = "".join(sha256(p.read_bytes()).hexdigest() + "  " + n + "\n" for n, p in sorted(paths.items()))
    need((root / "sha256.txt").read_bytes() == manifest.encode("ascii"), "sha256.txt mismatch")

    expected = {"summary.json", "results.json", "build.log"}
    for suite in SUITES:
        expected.update({f"{suite}-source.pack", f"{suite}-fixture.stdout", f"{suite}-fixture.stderr"})
        for lane in LANES:
            b = f"{suite}/{lane}"
            expected.update({
                f"{b}/gA.meta.json", f"{b}/build-pack.stdout", f"{b}/build-pack.stderr",
                f"{b}/before.db", f"{b}/initial.fiemap", f"{b}/pack.fiemap", f"{b}/meta.fiemap",
                f"{b}/disjointness.json", f"{b}/parked.fiemap", f"{b}/armed.fiemap", f"{b}/armed.json",
                f"{b}/contend-ex-after.json", f"{b}/unmounted.img", f"{b}/cleanup.json",
                f"{b}/worker/syscalls.txt", f"{b}/worker/parked.trace", f"{b}/worker/tracee.status",
                f"{b}/worker/parked-fdinfo.txt", f"{b}/worker/contend-ex-during.json",
                f"{b}/worker/contend-sh-during.json", f"{b}/worker/stdout.txt",
                f"{b}/worker/stderr.txt", f"{b}/worker/inspect.json",
                f"{b}/initial-mount-options.txt", f"{b}/initial-effective-options.txt",
                f"{b}/active-mount-options.txt", f"{b}/active-effective-options.txt",
            })
            if lane == "control":
                expected.update({
                    f"{b}/after.db", f"{b}/pinned-read/syscalls.txt", f"{b}/pinned-read/stdout.txt",
                    f"{b}/pinned-read/stderr.txt", f"{b}/pinned-read/inspect.json",
                })
            for phase in phases(lane):
                pb = f"{b}/{phase}"
                expected.update({
                    f"{pb}/mount.json", f"{pb}/pre-unmount.json", f"{pb}/unmounted.img",
                    f"{pb}/result.json", f"{pb}/pack-inspect.json",
                })
                if phase == "engine-rw":
                    expected.update({
                        f"{pb}/engine-recover/syscalls.txt", f"{pb}/engine-recover/stdout.txt",
                        f"{pb}/engine-recover/stderr.txt",
                    })
                else:
                    for binding in ("exact", "changed"):
                        expected.update({
                            f"{pb}/reconcile-{binding}/syscalls.txt",
                            f"{pb}/reconcile-{binding}/stdout.txt",
                            f"{pb}/reconcile-{binding}/stderr.txt",
                        })
    actual = set(paths)
    need(actual == expected, f"exact artifact mismatch extra={actual-expected} missing={expected-actual}")

    summary = load(root / "summary.json")
    need(summary["commit"] == head and summary["machine"] in ("x86_64", "aarch64") and
         summary["qualification"] == QUALIFICATION and len(summary["sqlite_source_id"]) > 32 and
         summary["strace"].startswith("strace -- version"), "summary identity")
    need(all(type(summary[k]) is type(v) and summary[k] == v for k, v in NONCLAIMS.items()), "nonclaims")

    states = expected_pub_states()
    results = load(root / "results.json")
    need(isinstance(results, list) and len(results) == 4, "results count")
    idx = 0
    for suite in SUITES:
        fx = json.loads((root / f"{suite}-fixture.stdout").read_bytes())
        sp = (root / f"{suite}-source.pack").read_bytes()
        need(len(sp) == PACK_BYTES and sha256(sp).hexdigest() == fx["sha256"] and fx["suite"] == suite,
             f"{suite} fixture")
        for lane in LANES:
            f = root / suite / lane
            row = results[idx]
            idx += 1
            fault = lane == "fault"
            verify_meta(load(f / "gA.meta.json"), suite, fx["sha256"], fx["pack_id"])
            verify_build_complete(json.loads((f / "build-pack.stdout").read_bytes()), fx["sha256"])
            need(inspect(f / "before.db") == states["after_setup"], "before sql")

            target = extent((f / "initial.fiemap").read_bytes())
            need(extent((f / "parked.fiemap").read_bytes()) == target and
                 extent((f / "armed.fiemap").read_bytes()) == target, "fiemap drift")
            p_ranges = parse_multi_fiemap((f / "pack.fiemap").read_bytes(), PACK_BYTES)
            m_ranges = parse_multi_fiemap((f / "meta.fiemap").read_bytes(), (f / "gA.meta.json").stat().st_size)
            assert_disjoint_from_block(target, p_ranges, "pack")
            assert_disjoint_from_block(target, m_ranges, "meta")
            disj = load(f / "disjointness.json")
            need(disj == dict(target=target, pack_ranges=p_ranges, meta_ranges=m_ranges), "disjointness json")

            wf = f / "worker"
            mode = "publish-fault" if fault else "publish-control"
            raw_t = (wf / "syscalls.txt").read_text(encoding="ascii")
            park_t = (wf / "parked.trace").read_text(encoding="ascii")
            need(raw_t.startswith(park_t), "parked prefix drift")
            d = _dir_from_trace(raw_t)
            pe = parse_eio_trace(park_t, d, mode, partial=True)
            ev = parse_eio_trace(raw_t, d, mode)
            w_w = qualify_eio_trace(ev, mode, parked=pe)
            verify_fdinfo((wf / "parked-fdinfo.txt").read_text(encoding="utf-8"))
            verify_contender(load(wf / "contend-ex-during.json"), "ex", False)
            verify_contender(load(wf / "contend-sh-during.json"), "sh", False)
            verify_contender(load(f / "contend-ex-after.json"), "ex", True)
            verify_inspection(load(wf / "inspect.json"), True, fx["sha256"], fx["sha256"])
            exp_rep = dict(
                status="UNKNOWN" if fault else "MODEL_COMMITTED",
                sqlite_error="SQLITE_IOERR_FSYNC" if fault else None,
                error_stage="commit" if fault else None, config=CONFIG,
            )
            exp_marks = PARK_MARKS + ["released"] + ([] if fault else ["after-commit"]) + ["publish-returned", "lease-released"]
            exp_std = (b"".join(("CS_MARK:" + m + "\n").encode("ascii") for m in exp_marks) +
                       canonical(dict(mode=mode, reply=exp_rep)) + b"\n")
            need((wf / "stdout.txt").read_bytes() == exp_std and (wf / "stderr.txt").read_bytes() == b"",
                 "worker stdout/stderr mismatch")
            need(row["worker"] == w_w, "worker witness mismatch")

            if not fault:
                need(inspect(f / "after.db") == states["after_publish"], "control sql")
                _replay_normal(
                    f / "pinned-read", "pinned-read", fx["sha256"],
                    dict(status="PINNED_OK", ref="gA", revision=1, owner="A", epoch=1, pack_digest=fx["sha256"]),
                    ["lease-open", "lease-acquired", "read-entry", "pack-verified", "read-returned", "lease-released"],
                )

            cur_img = (f / "unmounted.img").read_bytes()
            need(len(cur_img) == SIZE and sha256(cur_img).hexdigest() == row["unmounted_sha256"], "unmounted img")
            for phase in phases(lane):
                pf = f / phase
                mr = load(pf / "mount.json")
                verify_remount_record(mr, phase)
                need(load(pf / "pre-unmount.json") == mr, "mount drift")
                after_img = (pf / "unmounted.img").read_bytes()
                need(len(after_img) == SIZE, "phase image size")
                if phase == "engine-rw":
                    need(after_img != cur_img, "engine-rw image unchanged")
                    _replay_normal(
                        pf / "engine-recover", "engine-recover", None,
                        dict(kind="ENGINE_REOPEN", operations=0, config=CONFIG),
                        ["lease-open", "lease-acquired", "recover-entry", "recover-returned", "lease-released"],
                    )
                else:
                    need(after_img == cur_img, f"RO phase {phase} mutated image")
                    hot = fault and phase == "initial-ro"
                    for binding in ("exact", "changed"):
                        _replay_normal(
                            pf / f"reconcile-{binding}", f"reconcile-{binding}", None,
                            expected_reconcile_reply(lane, phase, binding),
                            ["entry", "returned"], hot=hot,
                        )
                verify_inspection(load(pf / "pack-inspect.json"), True, fx["sha256"], fx["sha256"])
                cur_img = after_img

    print("SQLite immutable Pack publication EIO and recovery: 4/4 cases PASS; no production authority")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--output", required=True, type=Path)
    p.add_argument("--head", required=True)
    a = p.parse_args()
    audit(a.output, a.head)
