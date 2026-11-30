"""Hosted-only private ext4 capability; no anchor, recovery or durability claim."""
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import uuid

from dm_error_preflight import owned_loop, owned_mapper, run, table
from directory_eio_oracle import BLOCK, SIZE, SECTORS
from run_directory_eio import mount_rw, qualify_mount, observed_unmount
from integrated_crash_oracle import require, sha
from run import ROOT, LAB, DLL, digest, invoke
from ledger_io_oracle import witness

sys.path.insert(0, str(ROOT / "tools/repository-preflight"))
from intent_model import Binding, Kind, Record
from intent_framing import encode_history, scan, ScanState


def main():
    require(os.environ.get("GITHUB_ACTIONS") == "true" and
            os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted" and os.getuid() != 0,
            "restricted to unprivileged hosted Linux")
    root = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    require(ROOT != root and ROOT not in root.parents and
            not run("git", "-C", ROOT, "status", "--porcelain"), "unsafe or dirty checkout")
    require(shutil.which("strace") is not None, "strace unavailable")
    evidence = root / "repository-private-ledger-evidence"
    evidence.mkdir()
    ledger_id = bytes.fromhex("ab"*32)
    binding = Binding("01"*32,"02"*32,"03"*32,65850)
    records = (Record(Kind.INTENT,binding),Record(Kind.PREPARED,binding))
    data, anchor = encode_history(ledger_id,records)
    source = evidence / "fixture.bin"
    source.write_bytes(data)
    (evidence / "manifest.json").write_text(json.dumps(dict(
        commit=run("git","-C",ROOT,"rev-parse","HEAD"), machine=os.uname().machine,
        kernel=os.uname().release, sdk=run("dotnet","--version"), ledger_id=ledger_id.hex(),
        fixture_sha256=sha(data), qualification="private-ledger-io-only"),indent=2),encoding="utf-8")
    work = Path(tempfile.mkdtemp(prefix="chunkshift-private-ledger-",dir=root))
    image,point = work/"backing.img",work/"mount"
    point.mkdir()
    token = "CHUNKSHIFT-LEDGER-" + uuid.uuid4().hex
    name = token.lower()
    loop = device = None
    loop_attempted = mapper_attempted = created = mount_attempted = mounted = False
    rows = []
    try:
        with (evidence/"build.log").open("x",encoding="utf-8") as log:
            subprocess.run(["dotnet","build",str(LAB/"ChunkShift.Repository.CrashLab.csproj"),"-c","Release"],
                           cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,check=True)
        with image.open("xb") as stream:
            stream.truncate(SIZE)
        loop_attempted = True
        loop = run("sudo","losetup","--find","--show","--nooverlap",image)
        identity = owned_loop(loop,image)
        linear = f"0 {SECTORS} linear {identity} 0"
        mapper_attempted = True
        run("sudo","dmsetup","create",name,"--uuid",token,"--table",linear)
        created = True
        device = owned_mapper(name,token)
        require(int(run("sudo","blockdev","--getsize64",device)) == SIZE,"mapper extent")
        table(name,linear)
        run("sudo","mkfs.ext4","-F","-q","-b",str(BLOCK),"-m","0","-J","size=4",
            "-O","^fast_commit","-e","remount-ro","-E","lazy_itable_init=0,lazy_journal_init=0",device)
        mount_attempted = True
        mount_rw(point,device)
        mounted = True
        qualify_mount(point,device,name,token,evidence,"ledger")
        run("sudo","chown",f"{os.getuid()}:{os.getgid()}","--",point)
        changed = bytes([data[0]^1])+data[1:192]
        expected = {"success":data,"collision":b"\x11\x12\x13","prefix":changed,
                    "replacement":data[:192],"after-write":data,"cancel":data[:192],
                    "invalid-frame":data[:192]}
        for mode, want in expected.items():
            parent = point / mode
            parent.mkdir()
            path = parent / "intent.lab"
            require(parent.stat().st_dev == device.stat().st_rdev,"private mount mismatch")
            if mode == "success":
                command = ["strace","-ff","-ttt","-yy","-s","4096","-qq",
                           "-e","trace=openat,close,fsync,fdatasync,pwrite64",
                           "-o",str(evidence/"success-trace"),"dotnet",str(DLL),
                           "private-ledger",str(source),str(parent),mode]
                with subprocess.Popen(command,cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                                      text=True,encoding="utf-8",start_new_session=True) as child:
                    try:
                        stdout,stderr = child.communicate(timeout=90)
                    finally:
                        if child.poll() is None:
                            os.killpg(child.pid,signal.SIGKILL)
                            child.wait(timeout=30)
                (evidence/"success.stdout").write_text(stdout,encoding="utf-8")
                (evidence/"success.stderr").write_text(stderr,encoding="utf-8")
                require(child.returncode == 0,"positive worker failed")
                row = json.loads(stdout)
                traces = [p.read_text(encoding="utf-8") for p in sorted(evidence.glob("success-trace.*"))]
                syscalls = witness(traces,path)
            else:
                row = invoke(["private-ledger",source,parent,mode],evidence,mode)
                syscalls = None
            # Bounded observation after worker exit. Do not repair or adopt.
            require(path.stat().st_size == len(want), "independent image extent differs")
            actual = path.read_bytes()
            require(actual == want, "independent image differs")
            require(row["mode"] == mode and row["bytes"] == len(want) and row["sha256"] == sha(want),
                    "worker image report differs")
            require(row["state"] == ("Observed" if mode == "success" else "ReconciliationRequired"),
                    "unsafe lifecycle")
            require(row["owned"] is (mode != "collision"),"ownership mismatch")
            if mode == "success":
                require(row["observed_bytes"] == 384 and all(row[k] for k in
                        ("writer_closed","reader_closed","parent_closed")),"success close markers")
            if mode != "success":
                expected_markers = {
                    "collision": ("CreateExclusive", "OpenParent", False, False, True, 0),
                    "prefix": ("VerifyPrefix", "OpenExisting", True, False, True, 192),
                    "replacement": ("OpenExisting", "OpenParent", True, False, True, 192),
                    "after-write": ("AppendFrame", "VerifyPrefix", True, False, True, 192),
                    "cancel": ("None", "None", False, False, False, 192),
                    "invalid-frame": ("None", "None", False, False, False, 192),
                }
                keys = ("attempted","completed","writer_closed","reader_closed","parent_closed","observed_bytes")
                require(tuple(row[k] for k in keys) == expected_markers[mode], "failure markers differ")
            if mode == "replacement":
                original = (parent/"intent.lab.original").read_bytes()
                require(original == want,"original changed")
                (evidence/"replacement-original.bin").write_bytes(original)
            require(source.read_bytes() == data,"fixture changed")
            # Deliberately do not use fixture anchor as recovery authority.
            diagnostic = scan(actual,ledger_id)
            if mode == "success":
                require(diagnostic.state is ScanState.UNANCHORED and diagnostic.records == records,
                        "independent semantic replay differs")
            (evidence/(mode+".bin")).write_bytes(actual)
            rows.append(dict(mode=mode,worker=row,syscalls=syscalls,scan=diagnostic.state.name,outcome="pass"))
        observed_unmount(point,device)
        mounted = mount_attempted = False
    finally:
        try:
            require(not mount_attempted or mounted,"ambiguous mount; retain fixture")
            if mounted:
                require(owned_mapper(name,token) == device,"cleanup mapper changed")
                observed_unmount(point,device)
            require(not os.path.ismount(point),"mount active")
            require(not loop_attempted or loop is not None,"ambiguous loop; retain fixture")
            require(not mapper_attempted or created,"ambiguous mapper; retain fixture")
            if created:
                owned_mapper(name,token)
                run("sudo","dmsetup","remove",name)
            if loop is not None:
                owned_loop(loop,image)
                run("sudo","losetup","--detach",loop)
                require(not run("sudo","losetup","--associated",image),"loop still associated")
            image.unlink(missing_ok=True)
            point.rmdir()
            work.rmdir()
            require(len(rows)==7,"incomplete case matrix")
            (evidence/"cases.jsonl").write_text("".join(json.dumps(dict(r,cleanup="confirmed"))+"\n" for r in rows),
                                               encoding="utf-8")
        finally:
            with (evidence/"sha256.txt").open("x",encoding="utf-8") as out:
                for p in sorted(evidence.iterdir()):
                    if p.is_file() and p.name != "sha256.txt":
                        out.write(f"{digest(p)}  {p.name}\n")
    print("Private ledger I/O: 7/7 PASS; capability only")


if __name__ == "__main__":
    main()
