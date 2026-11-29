"""Native directory fsync EIO on a disposable internal-journal ext4 image."""
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import uuid

from dm_error_preflight import owned_loop, owned_mapper, run, table
from directory_eio_oracle import BLOCK, SIZE, SECTORS, journal_extents, journal_table, journal_bytes, mount_policy, worker, syscall_witness
from run_ext4_read_eio import check_mount, unmount, switch
from run_integrated_fsync_eio import switch_live
from integrated_crash_oracle import require, sha
from run import ROOT, LAB, DLL, digest


def mount_rw(point, device):
    require(not os.path.ismount(point) and not list(point.iterdir()), "mountpoint not fresh")
    # Never permit panic-on-error. Long commit interval reduces background
    # commits before the intended sync; it is not a timing guarantee.
    run("sudo", "mount", "-t", "ext4", "-o",
        "rw,nodev,nosuid,noexec,noatime,errors=remount-ro,commit=600", device, point)
    # Return immediately after the mount command. The caller records that
    # state before attempting any further fallible qualification.


def qualify_mount(point, device, name, token, evidence, label):
    require(owned_mapper(name, token) == device, "mapper changed")
    check_mount(point, device, False)
    visible = run("findmnt", "--noheadings", "--output", "OPTIONS", "--mountpoint", point)
    (evidence / (label + "-mount-options.txt")).write_text(visible + "\n", encoding="utf-8")
    # The ext4 proc entry prints effective options including defaults.
    # Derive the kernel block name from the already UUID-checked device,
    # not a guessed dm-N or a user-supplied path.
    dev = device.stat().st_rdev
    sys = Path(f"/sys/dev/block/{os.major(dev)}:{os.minor(dev)}").resolve(strict=True)
    require(sys.name == device.name, "kernel block name mismatch")
    proc = Path("/proc/fs/ext4") / sys.name / "options"
    effective = proc.read_text(encoding="utf-8")
    (evidence / (label + "-effective-options.txt")).write_text(effective, encoding="utf-8")
    require(owned_mapper(name, token) == device, "mapper changed during qualification")
    check_mount(point, device, False)
    mount_policy(visible, effective)


def observed_unmount(point, device):
    options = run("findmnt", "--noheadings", "--output", "OPTIONS", "--mountpoint", point).split(",")
    require(("ro" in options) != ("rw" in options), "ambiguous mount mode")
    # An ext4 journal abort may remount read-only. Check identity, but
    # accept either observed mode for cleanup, never force/lazy unmount.
    unmount(point, device, "ro" in options)
    return options


def traced(directory, fault, evidence):
    label = "fault" if fault else "control"
    prefix = evidence / (label + "-trace")
    command = ["strace", "-ff", "-ttt", "-yy", "-s", "4096", "-qq",
               "-e", "trace=openat,close,fsync,fdatasync", "-o", str(prefix),
               "dotnet", str(DLL), "native-directory-eio", str(directory), label]
    with subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, encoding="utf-8", start_new_session=True,
                          env=dict(os.environ, LC_ALL="C")) as child:
        try:
            stdout, stderr = child.communicate(timeout=90)
        finally:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait(timeout=30)
    (evidence / (label + ".stdout")).write_text(stdout, encoding="utf-8")
    (evidence / (label + ".stderr")).write_text(stderr, encoding="utf-8")
    require(child.returncode == 0, label + " directory probe failed")
    row = json.loads(stdout)
    worker(row, fault)
    paths = sorted(evidence.glob(label + "-trace.*"))
    observed = syscall_witness([p.read_text(encoding="utf-8") for p in paths], directory, fault)
    return dict(worker=row, syscalls=observed)


def main():
    require(os.environ.get("GITHUB_ACTIONS") == "true" and
            os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted" and os.getuid() != 0,
            "restricted to unprivileged hosted Linux")
    root = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    require(ROOT != root and ROOT not in root.parents and
            not run("git", "-C", ROOT, "status", "--porcelain"), "unsafe or dirty checkout")
    require(all(shutil.which(x) is not None for x in ("strace", "debugfs", "dumpe2fs", "mkfs.ext4")),
            "missing required runner capability")
    evidence = root / "repository-directory-eio-evidence"
    evidence.mkdir()
    (evidence / "manifest.json").write_text(json.dumps(dict(
        commit=run("git", "-C", ROOT, "rev-parse", "HEAD"), machine=os.uname().machine,
        kernel=os.uname().release, sdk=run("dotnet", "--version"), strace=run("strace", "-V"),
        capacity=SIZE, qualification="native-directory-journal-eio-capability-only"),
        indent=2), encoding="utf-8")
    work = Path(tempfile.mkdtemp(prefix="chunkshift-directory-eio-", dir=root))
    image, point = work / "backing.img", work / "mount"
    point.mkdir()
    token = "CHUNKSHIFT-DIRECTORY-EIO-" + uuid.uuid4().hex
    name = token.lower()
    loop = device = None
    loop_attempted = mapper_attempted = created = False
    mount_attempted = mounted = False
    transition = active_fault = False
    try:
        with (evidence / "build.log").open("x", encoding="utf-8") as log:
            subprocess.run(["dotnet", "build", str(LAB / "ChunkShift.Repository.CrashLab.csproj"),
                            "-c", "Release"], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True)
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
        # Record filesystem defaults only while unmounted.
        (evidence / "initial-superblock.txt").write_text(
            run("dumpe2fs", "-h", image) + "\n", encoding="utf-8")
        # Establish a clean test directory and control with no active fault.
        mount_attempted = True
        mount_rw(point, device)
        mounted = True
        qualify_mount(point, device, name, token, evidence, "control")
        run("sudo", "chown", f"{os.getuid()}:{os.getgid()}", "--", point)
        directory = point / "private"
        directory.mkdir()
        control = traced(directory, False, evidence)
        require((directory / "control-entry").is_file() and
                not (directory / "fault-entry").exists(), "control entry mismatch")
        observed_unmount(point, device)
        mounted = mount_attempted = False

        # Only inspect the backing image while completely unmounted.
        header = run("dumpe2fs", "-h", image)
        inode = run("debugfs", "-R", "stat <8>", image)
        (evidence / "superblock.txt").write_text(header + "\n", encoding="utf-8")
        (evidence / "journal-inode.txt").write_text(inode + "\n", encoding="utf-8")
        extents = journal_extents(header, inode)
        initial = image.read_bytes()
        before_journal = journal_bytes(initial, extents)
        require(before_journal[:4] == bytes.fromhex("c03b3998"), "journal magic differs")
        fault = journal_table(identity, extents)
        # Re-mount while journal is still accessible. Switch only after
        # normal suspend has synchronized the already clean filesystem.
        mount_attempted = True
        mount_rw(point, device)
        mounted = True
        qualify_mount(point, device, name, token, evidence, "fault")
        require(directory.stat().st_dev == device.stat().st_rdev and
                (directory / "control-entry").is_file() and not (directory / "fault-entry").exists(),
                "private directory identity/control differs")
        transition = True
        observed = switch_live(point, device, name, token, linear, fault)
        transition = False
        active_fault = True
        # No metadata mutation before this worker's exclusive create.
        # Early create EIO/EROFS or successful fsync is not accepted.
        failed = traced(directory, True, evidence)
        options = observed_unmount(point, device)
        mounted = mount_attempted = False
        after = image.read_bytes()
        require(len(after) == SIZE, "failed image extent differs")
        after_journal = journal_bytes(after, extents)
        (evidence / "journal-before.bin").write_bytes(before_journal)
        (evidence / "journal-after.bin").write_bytes(after_journal)
        transition = True
        restored = switch(point, name, token, fault, linear)
        transition = False
        active_fault = False
        # Deliberately do not remount/replay/repair the aborted journal.
        # This is a failure witness, not recovery qualification.
        row = dict(control=control, failure=failed, journal_start=extents[0][1],
                   journal_extents=extents, journal_blocks=sum(count for _, _, count in extents),
                   block=BLOCK, linear=linear, fault_table=observed, restored_table=restored,
                   before_image_sha256=sha(initial), after_image_sha256=sha(after),
                   journal_before_sha256=sha(before_journal),
                   journal_after_sha256=sha(after_journal),
                   final_mount_options=options, outcome="pass")
    finally:
        try:
            require(not transition, "ambiguous mapper transition; fixture retained")
            require(not mount_attempted or mounted, "ambiguous mount; fixture retained")
            if mounted:
                # A policy rejection after a successful mount does not
                # erase ownership. Revalidate UUID and actual mount before
                # ordinary checked unmount; never unmount a foreign device.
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
        finally:
            with (evidence / "sha256.txt").open("x", encoding="utf-8") as out:
                for item in sorted(evidence.iterdir()):
                    if item.is_file() and item.name != "sha256.txt":
                        out.write(f"{digest(item)}  {item.name}\n")
    row["cleanup"] = "confirmed"
    (evidence / "result.json").write_text(json.dumps(row, indent=2), encoding="utf-8")
    with (evidence / "sha256.txt").open("a", encoding="utf-8") as out:
        out.write(f"{digest(evidence / 'result.json')}  result.json\n")
    print("Native directory barrier EIO: create PASS; fsync errno 5 PASS; checked close PASS")


if __name__ == "__main__":
    main()
