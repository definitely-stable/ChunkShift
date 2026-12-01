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
from anchor_capability_oracle import witness
from anchor_capability_probe import MODES

sys.path.insert(0, str(ROOT / "tools/repository-preflight"))
from intent_model import Binding, Kind, Record
from intent_framing import encode_history, scan, ScanState
from anchor_framing import Identity, Record as AnchorRecord, encode as encode_anchor


def main():
    require(os.environ.get("GITHUB_ACTIONS") == "true" and
            os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted" and os.getuid() != 0,
            "restricted to unprivileged hosted Linux")
    root = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    require(ROOT != root and ROOT not in root.parents and
            not run("git", "-C", ROOT, "status", "--porcelain"), "unsafe or dirty checkout")
    require(shutil.which("strace") is not None, "strace unavailable")
    evidence = root / "repository-anchor-capability-evidence"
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
        fixture_sha256=sha(data), repository_id="cd"*32, qualification="anchor-capability-only"),indent=2),encoding="utf-8")
    work = Path(tempfile.mkdtemp(prefix="chunkshift-anchor-",dir=root))
    image,point = work/"backing.img",work/"mount"
    point.mkdir()
    token = "CHUNKSHIFT-ANCHOR-" + uuid.uuid4().hex
    name = token.lower()
    loop = device = None
    loop_attempted = mapper_attempted = created = mount_attempted = mounted = False
    rows = []
    unmount_attempted = False
    try:
        build_log=evidence/"build.log"
        try:
            with build_log.open("x",encoding="utf-8") as log:
                subprocess.run(["dotnet","build",str(LAB/"ChunkShift.Repository.CrashLab.csproj"),"-c","Release"],
                               cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,check=True)
        except subprocess.CalledProcessError:
            print(build_log.read_text(encoding="utf-8",errors="replace"),file=sys.stderr,flush=True)
            raise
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
        anchor_identity=Identity(bytes.fromhex("cd"*32),ledger_id)
        anchors=[encode_anchor(AnchorRecord(anchor_identity,encode_history(ledger_id,records[:n])[1]))
                 for n in range(3)]
        sentinel=b"collision"
        expected={
            "success":(data,{"anchor.lab":anchors[2]}),
            "missing":(b"",{"saved.lab":anchors[0]}),
            "temp-collision":(data[:192],{"anchor.lab":anchors[0],"anchor-1.tmp":sentinel}),
            "replaced":(data[:192],{"anchor.lab":anchors[0],"saved.lab":anchors[0],"anchor-1.tmp":anchors[1]}),
            "bootstrap-collision":(b"",{"anchor.lab":sentinel,"anchor-0.tmp":anchors[0]}),
        }
        for mode in MODES:
            command=[sys.executable,"-B",str(LAB/"anchor_capability_probe.py"),str(point),mode,
                     str(source),str(evidence),str(device.stat().st_rdev)]
            if mode=="success":
                command=["strace","-ff","-ttt","-yy","-s","4096","-qq",
                         "-e","trace=openat,close,write,read,fsync,flock,renameat,renameat2",
                         "-o",str(evidence/"success-trace"),*command]
            with subprocess.Popen(command,cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                                  text=True,encoding="utf-8",start_new_session=True) as child:
                try:
                    stdout,stderr=child.communicate(timeout=120)
                finally:
                    if child.poll() is None:
                        os.killpg(child.pid,signal.SIGKILL)
                        child.wait(timeout=30)
            (evidence/(mode+".stdout")).write_text(stdout,encoding="utf-8")
            (evidence/(mode+".stderr")).write_text(stderr,encoding="utf-8")
            require(child.returncode==0,"anchor worker failed: "+stderr[-4000:])
            row=json.loads(stdout)
            require(row["mode"]==mode and row["lock_blocked"] and row["lock_released"] and
                    row["reallocation_rejected"],"lease evidence differs")
            parent=point/mode
            ledger,files=expected[mode]
            require(set(p.name for p in parent.iterdir())==set(files)|{"intent.lab"},"directory inventory differs")
            for filename,want in dict(files,**{"intent.lab":ledger}).items():
                file=parent/filename
                require(file.stat().st_size==len(want),"file extent differs")
                actual=file.read_bytes()
                require(actual==want,"actual file differs")
                (evidence/f"{mode}-final-{filename}.bin").write_bytes(actual)
            require(len(row["history"])==(3 if mode=="success" else 0 if mode=="bootstrap-collision" else 1),
                    "ACK history differs")
            for h in row["history"]:
                n=h["count"]
                require((evidence/f"{mode}-anchor-{n}.bin").read_bytes()==anchors[n] and
                        h["sha256"]==sha(anchors[n]),"archived anchor differs")
            syscalls=None
            if mode=="success":
                trace=(evidence/f"success-trace.{row['pid']}").read_text(encoding="utf-8")
                syscalls=witness(trace,parent)
            require(source.read_bytes()==data,"fixture changed")
            rows.append(dict(mode=mode,worker=row,syscalls=syscalls,outcome="pass"))
        unmount_attempted = True
        observed_unmount(point,device)
        mounted = mount_attempted = False
    finally:
        try:
            require(not mount_attempted or mounted,"ambiguous mount; retain fixture")
            if mounted:
                require(not unmount_attempted,"ambiguous unmount; retain fixture, no retry")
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
            (evidence/"cases.jsonl").write_text("".join(json.dumps(dict(r,cleanup="confirmed"))+"\n" for r in rows),
                                               encoding="utf-8")
        finally:
            with (evidence/"sha256.txt").open("x",encoding="utf-8") as out:
                for p in sorted(evidence.iterdir()):
                    if p.is_file() and p.name != "sha256.txt":
                        out.write(f"{digest(p)}  {p.name}\n")
    require(len(rows)==5,"incomplete case matrix")
    print("Anchor I/O: 5/5 PASS; capability only")


if __name__ == "__main__":
    main()
