"""Hosted-only real integrated directory fsync EIO, no replay or adoption."""
import json
import os
from pathlib import Path
import queue
import shutil
import signal
import subprocess
import tempfile
import threading
import uuid

from dm_error_preflight import owned_loop, owned_mapper, run, table
from directory_eio_oracle import BLOCK, SIZE, SECTORS, journal_extents, journal_table, journal_bytes
from run_directory_eio import mount_rw, qualify_mount, observed_unmount
from run_ext4_read_eio import switch
from run_integrated_fsync_eio import switch_live
from integrated_crash_oracle import NAME, PACK_BYTES, fixture_witness, check_inspection, require, sha
from integrated_directory_eio_oracle import MARKER, checkpoint, result, trace_witness
from run import ROOT, LAB, DLL, invoke, digest
from run_integrated import fresh_control


def pack_snapshot(parent, expected, marker):
    paths = {p.name: p for p in parent.iterdir()}
    require(set(paths) == ({NAME, MARKER} if marker else {NAME}), "unexpected private entries")
    require(all(p.is_file() and not p.is_symlink() for p in paths.values()), "unexpected entry type")
    require(paths[NAME].stat().st_size == PACK_BYTES and paths[NAME].read_bytes() == expected,
            "Pack extent or bytes differ")
    if marker:
        require(paths[MARKER].stat().st_size == 0, "marker not empty")
    return paths[NAME].read_bytes()


def traced(source, parent, expected, evidence, label, fault, arm):
    prefix = evidence / (label + "-trace")
    command = ["strace", "-ff", "-ttt", "-yy", "-s", "4096", "-qq",
               "-e", "trace=openat,close,fsync,fdatasync", "-o", str(prefix),
               "dotnet", str(DLL), "integrated-directory-eio", str(source), str(parent),
               "fault" if fault else "control"]
    with (evidence / (label + ".stderr")).open("x", encoding="utf-8") as stderr:
        with subprocess.Popen(command, cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=stderr, text=True, encoding="utf-8", start_new_session=True,
                              env=dict(os.environ, LC_ALL="C")) as child:
            messages = queue.Queue()
            reader = threading.Thread(target=lambda: messages.put(child.stdout.readline()), daemon=True)
            reader.start()
            try:
                line = messages.get(timeout=90)
                reader.join(timeout=5)
                require(not reader.is_alive(), "checkpoint reader still running")
                (evidence / (label + "-checkpoint.json")).write_text(line, encoding="utf-8")
                marker = json.loads(line)
                pid = marker["pid"]
                status = Path(f"/proc/{pid}/status").read_text()
                require(child.poll() is None and os.getpgid(pid) == child.pid and
                        any(l.split() == ["TracerPid:", str(child.pid)] for l in status.splitlines()),
                        "checkpoint not from dedicated tracee")
                checkpoint(marker, expected, pid, parent / NAME)
                before = pack_snapshot(parent, expected, False)
                (evidence / (label + "-before.pack")).write_bytes(before)
                inspected = invoke(["integrated-inspect", source, parent / NAME], evidence, label + "-before-inspect")
                check_inspection(inspected, before, expected)
                arm()
                require(child.poll() is None, "child exited before barrier release")
                child.stdin.write("continue\n")
                child.stdin.flush()
                stdout, _ = child.communicate(timeout=90)
                (evidence / (label + "-result.json")).write_text(stdout, encoding="utf-8")
                require(child.returncode == 0, "integrated directory child failed")
                row = json.loads(stdout)
                result(row, expected, fault)
                traces = sorted(evidence.glob(label + "-trace.*"))
                syscalls = trace_witness([p.read_text(encoding="utf-8") for p in traces], parent, fault)
            finally:
                if child.poll() is None:
                    os.killpg(child.pid, signal.SIGKILL)
                    child.wait(timeout=30)
                reader.join(timeout=5)
    after = pack_snapshot(parent, expected, True)
    (evidence / (label + "-after.pack")).write_bytes(after)
    # Observation of a complete private Pack is not adoption or durability.
    inspected_after = invoke(["integrated-inspect", source, parent / NAME], evidence, label + "-after-inspect")
    check_inspection(inspected_after, after, expected)
    require(source.read_bytes() == expected and pack_snapshot(parent, expected, True) == after,
            "inspection modified source or candidate")
    return dict(marker=marker, worker=row, syscalls=syscalls, before_sha256=sha(before),
                after_sha256=sha(after), before_inspection=inspected, after_inspection=inspected_after)


def case(root, evidence, suite):
    source = evidence / (suite + "-source.pack")
    fixture = invoke(["integrated-fixture", suite, source], evidence, suite + "-fixture")
    expected = source.read_bytes()
    fixture_witness(expected, fixture, suite)
    work = Path(tempfile.mkdtemp(prefix="chunkshift-integrated-directory-", dir=root))
    image, point = work / "backing.img", work / "mount"
    point.mkdir()
    token = "CHUNKSHIFT-IDIRECTORY-" + uuid.uuid4().hex
    name = token.lower()
    loop = device = None
    loop_attempted = mapper_attempted = created = False
    mount_attempted = mounted = False
    transition = active_fault = False
    observed = None
    try:
        with image.open("xb") as stream:
            stream.truncate(SIZE)
        loop_attempted = True
        loop = run("sudo", "losetup", "--find", "--show", "--nooverlap", image)
        identity = owned_loop(loop, image)
        linear = f"0 {SECTORS} linear {identity} 0"
        mapper_attempted = True
        run("sudo", "dmsetup", "create", name, "--uuid", token, "--table", linear)
        created = True
        device = owned_mapper(name, token)
        require(int(run("sudo", "blockdev", "--getsize64", device)) == SIZE, "mapper extent")
        table(name, linear)
        require(not os.path.ismount(point), "unexpected mount")
        run("sudo", "mkfs.ext4", "-F", "-q", "-b", str(BLOCK), "-m", "0",
            "-J", "size=4", "-O", "^fast_commit", "-e", "remount-ro",
            "-E", "lazy_itable_init=0,lazy_journal_init=0", device)
        mount_attempted = True
        mount_rw(point, device)
        mounted = True
        qualify_mount(point, device, name, token, evidence, suite + "-control")
        run("sudo", "chown", f"{os.getuid()}:{os.getgid()}", "--", point)
        control_parent, fault_parent = point / "control", point / "fault"
        control_parent.mkdir()
        fault_parent.mkdir()
        control = traced(source, control_parent, expected, evidence, suite + "-control", False, lambda: None)
        observed_unmount(point, device)
        mounted = mount_attempted = False
        header = run("dumpe2fs", "-h", image)
        inode = run("debugfs", "-R", "stat <8>", image)
        (evidence / (suite + "-superblock.txt")).write_text(header + "\n", encoding="utf-8")
        (evidence / (suite + "-journal-inode.txt")).write_text(inode + "\n", encoding="utf-8")
        extents = journal_extents(header, inode)
        before_journal = journal_bytes(image.read_bytes(), extents)
        require(before_journal[:4] == bytes.fromhex("c03b3998"), "journal magic differs")
        fault = journal_table(identity, extents)
        (evidence / (suite + "-journal-before.bin")).write_bytes(before_journal)
        mount_attempted = True
        mount_rw(point, device)
        mounted = True
        qualify_mount(point, device, name, token, evidence, suite + "-fault")
        require(fault_parent.stat().st_dev == device.stat().st_rdev and not list(fault_parent.iterdir()),
                "fault parent mismatch")

        def arm():
            nonlocal transition, active_fault, observed
            transition = True
            observed = switch_live(point, device, name, token, linear, fault)
            transition = False
            active_fault = True

        failed = traced(source, fault_parent, expected, evidence, suite + "-fault", True, arm)
        require(active_fault and observed is not None, "fault not activated")
        options = observed_unmount(point, device)
        mounted = mount_attempted = False
        after_journal = journal_bytes(image.read_bytes(), extents)
        (evidence / (suite + "-journal-after.bin")).write_bytes(after_journal)
        transition = True
        restored = switch(point, name, token, fault, linear)
        transition = False
        active_fault = False
        # Never mount or replay the failed filesystem. Fresh control on the
        # ordinary hosted filesystem is independent of the quarantined image.
        fresh_control(source, work / "fresh", expected, evidence, suite + "-fresh")
        shutil.rmtree(work / "fresh")
        row = dict(suite=suite, source_sha256=sha(expected), control=control, failure=failed,
                   journal_extents=extents, journal_blocks=sum(n for _, _, n in extents),
                   journal_before_sha256=sha(before_journal), journal_after_sha256=sha(after_journal),
                   linear=linear, fault_table=observed, restored_table=restored,
                   final_mount_options=options, fresh="pass", outcome="pass")
    finally:
        require(not transition, "ambiguous mapper transition; fixture retained")
        require(not mount_attempted or mounted, "ambiguous mount; fixture retained")
        if mounted:
            require(owned_mapper(name, token) == device, "cleanup mapper changed")
            observed_unmount(point, device)
        require(not os.path.ismount(point), "mount still active")
        require(not loop_attempted or loop is not None, "ambiguous loop; fixture retained")
        require(not mapper_attempted or created, "ambiguous mapper; fixture retained")
        if active_fault:
            switch(point, name, token, fault, linear)
        if created:
            owned_mapper(name, token)
            run("sudo", "dmsetup", "remove", name)
        if loop is not None:
            owned_loop(loop, image)
            run("sudo", "losetup", "--detach", loop)
            require(not run("sudo", "losetup", "--associated", image), "loop still associated")
        image.unlink(missing_ok=True)
        point.rmdir()
        work.rmdir()
    row["cleanup"] = "confirmed"
    return row


def main():
    require(os.environ.get("GITHUB_ACTIONS") == "true" and
            os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted" and os.getuid() != 0,
            "restricted to unprivileged hosted Linux")
    root = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    require(ROOT != root and ROOT not in root.parents and
            not run("git", "-C", ROOT, "status", "--porcelain"), "unsafe or dirty checkout")
    require(all(shutil.which(x) is not None for x in ("strace", "debugfs", "dumpe2fs", "mkfs.ext4")),
            "missing required runner capability")
    evidence = root / "repository-integrated-directory-eio-evidence"
    evidence.mkdir()
    (evidence / "manifest.json").write_text(json.dumps(dict(
        commit=run("git", "-C", ROOT, "rev-parse", "HEAD"), machine=os.uname().machine,
        kernel=os.uname().release, sdk=run("dotnet", "--version"), strace=run("strace", "-V"),
        qualification="integrated-directory-journal-eio-with-marker-only"), indent=2), encoding="utf-8")
    try:
        with (evidence / "build.log").open("x", encoding="utf-8") as log:
            subprocess.run(["dotnet", "build", str(LAB / "ChunkShift.Repository.CrashLab.csproj"),
                            "-c", "Release"], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True)
        with (evidence / "cases.jsonl").open("x", encoding="utf-8") as rows:
            for suite in ("sha256", "blake3"):
                rows.write(json.dumps(case(root, evidence, suite), sort_keys=True) + "\n")
                rows.flush()
        print("Integrated directory fsync EIO with marker: 2/2 PASS")
    finally:
        with (evidence / "sha256.txt").open("x", encoding="utf-8") as out:
            for item in sorted(evidence.iterdir()):
                if item.is_file() and item.name != "sha256.txt":
                    out.write(f"{digest(item)}  {item.name}\n")


if __name__ == "__main__":
    main()
