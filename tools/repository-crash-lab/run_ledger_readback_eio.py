"""Hosted-only same-data-block ledger readback EIO. No remount or journal replay."""
import ctypes
import mmap
import fcntl
import json
import os
from pathlib import Path
import queue
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import uuid

from dm_error_preflight import owned_loop, owned_mapper, run, table
from ext4_read_eio_oracle import BLOCK, SIZE, FIEMAP, error_table
from run_ext4_read_eio import switch
from run_integrated_fsync_eio import switch_live
from run_directory_eio import mount_rw, qualify_mount, observed_unmount
from integrated_crash_oracle import require, sha
from ledger_fsync_eio_oracle import extent_zero
from ledger_readback_eio_oracle import checkpoint, result, witness, physical
from run import ROOT, LAB, DLL, digest

sys.path.insert(0,str(ROOT/"tools/repository-preflight"))
from intent_model import Binding, Kind, Record
from intent_framing import encode_history, scan, ScanState


def target_extent(path):
    buffer = bytearray(88)
    struct.pack_into("<QQIIII",buffer,0,0,BLOCK,0,0,1,0)
    with path.open("rb",buffering=0) as stream:
        fcntl.ioctl(stream.fileno(),FIEMAP,buffer,True)
    return extent_zero(buffer)


def evict(path):
    fd=os.open(path,os.O_RDONLY|os.O_CLOEXEC)
    try:
        require(os.fstat(fd).st_size==384,"cache geometry differs")
        os.posix_fadvise(fd,0,0,os.POSIX_FADV_DONTNEED)
        page=os.sysconf("SC_PAGE_SIZE")
        require(page>=384,"unexpected page size")
        vector=(ctypes.c_ubyte*1)()
        libc=ctypes.CDLL(None,use_errno=True)
        mincore=libc.mincore
        mincore.argtypes=[ctypes.c_void_p,ctypes.c_size_t,ctypes.POINTER(ctypes.c_ubyte)]
        mincore.restype=ctypes.c_int
        with mmap.mmap(fd,384,access=mmap.ACCESS_COPY) as mapping:
            address=ctypes.c_char.from_buffer(mapping)
            try:
                require(mincore(ctypes.addressof(address),384,vector)==0,
                        f"mincore errno={ctypes.get_errno()}")
            finally:
                del address
        require(not vector[0]&1,"ledger page still resident; no fallback")
        return dict(page_bytes=page,vector=list(vector),target_resident=False)
    finally:
        os.close(fd)


def case(root,evidence,source,fixture,ledger_id,fault):
    label = "fault" if fault else "control"
    work = Path(tempfile.mkdtemp(prefix="chunkshift-ledger-readback-",dir=root))
    image,point = work/"backing.img",work/"mount"
    point.mkdir()
    token = "CHUNKSHIFT-LREAD-"+uuid.uuid4().hex
    name = token.lower()
    loop = device = None
    loop_attempted = mapper_attempted = created = mount_attempted = mounted = False
    transition = active_fault = False
    try:
        with image.open("xb") as stream:
            stream.truncate(SIZE)
        loop_attempted = True
        loop = run("sudo","losetup","--find","--show","--nooverlap",image)
        identity = owned_loop(loop,image)
        linear = f"0 {SIZE//512} linear {identity} 0"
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
        qualify_mount(point,device,name,token,evidence,label)
        run("sudo","chown",f"{os.getuid()}:{os.getgid()}","--",point)
        parent = point/"private"
        parent.mkdir()
        path = parent/"intent.lab"
        command = ["strace","-ff","-ttt","-yy","-s","4096","-qq",
                   "-e","trace=openat,close,fsync,fdatasync,pwrite64,pread64",
                   "-o",str(evidence/(label+"-trace")),"dotnet",str(DLL),
                   "ledger-readback-eio",str(source),str(parent),label]
        with (evidence/(label+".stderr")).open("x",encoding="utf-8") as stderr:
            with subprocess.Popen(command,cwd=ROOT,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                  stderr=stderr,text=True,encoding="utf-8",start_new_session=True,
                                  env=dict(os.environ,LC_ALL="C")) as child:
                messages = queue.Queue()
                reader = threading.Thread(target=lambda: messages.put(child.stdout.readline()),daemon=True)
                reader.start()
                try:
                    line = messages.get(timeout=90)
                    reader.join(timeout=5)
                    require(not reader.is_alive() and child.poll() is None,"worker not parked")
                    (evidence/(label+"-checkpoint.json")).write_text(line,encoding="utf-8")
                    marker = json.loads(line)
                    pid = marker["pid"]
                    status = Path(f"/proc/{pid}/status").read_text()
                    require(os.getpgid(pid)==child.pid and any(l.split()==["TracerPid:",str(child.pid)]
                            for l in status.splitlines()),"checkpoint tracee identity")
                    checkpoint(marker,path,pid,fixture)
                    require(path.stat().st_dev==device.stat().st_rdev and path.stat().st_size==384,
                            "ledger extent/device differs")
                    actual = path.read_bytes()
                    require(actual==fixture,"flushed image differs")
                    (evidence/(label+"-before.bin")).write_bytes(actual)
                    target = target_extent(path)
                    fault_table = error_table(identity,target)
                    observed = linear
                    if fault:
                        transition = True
                        observed = switch_live(point,device,name,token,linear,fault_table)
                        transition = False
                        active_fault = True
                        require(target_extent(path)==target,"extent moved during switch")
                    cache = evict(path)
                    (evidence/(label+"-cache.json")).write_text(json.dumps(cache),encoding="utf-8")
                    require(child.poll() is None,"worker exited before release")
                    child.stdin.write("continue\n")
                    child.stdin.flush()
                    stdout,_ = child.communicate(timeout=90)
                    (evidence/(label+"-result.json")).write_text(stdout,encoding="utf-8")
                    require(child.returncode==0,"ledger worker failed")
                    row = json.loads(stdout)
                    result(row,fault)
                    traces = [p.read_text(encoding="utf-8") for p in sorted(evidence.glob(label+"-trace.*"))]
                    syscalls = witness(traces,path,fault=fault)
                finally:
                    if child.poll() is None:
                        os.killpg(child.pid,signal.SIGKILL)
                        child.wait(timeout=30)
                    reader.join(timeout=5)
        if not fault:
            require(path.stat().st_size==384,"positive extent differs")
            actual = path.read_bytes()
            require(actual==fixture,"positive actual bytes differ")
            diagnostic = scan(actual,ledger_id)
            require(diagnostic.state is ScanState.UNANCHORED and len(diagnostic.records)==2,
                    "positive semantic replay differs")
            (evidence/(label+"-actual.bin")).write_bytes(actual)
        # No faulted file read, retries, raw mounted I/O, remount or replay.
        observed_unmount(point,device)
        mounted = mount_attempted = False
        with image.open("rb") as backing:
            require(backing.seek(target)==target,"physical seek differs")
            block = backing.read(BLOCK)
        (evidence/(label+"-physical.bin")).write_bytes(block)
        physical_result = physical(block,fixture)
        restored = linear
        if active_fault:
            transition = True
            restored = switch(point,name,token,fault_table,linear)
            transition = active_fault = False
        require(source.read_bytes()==fixture,"source mutated")
        output = dict(mode=label,target=target,logical_offset=0,block=BLOCK,marker=marker,
                      worker=row,syscalls=syscalls,physical=physical_result,cache=cache,linear=linear,
                      observed_table=observed,restored_table=restored,outcome="pass")
    finally:
        require(not transition,"ambiguous table transition; retain private fixture")
        require(not mount_attempted or mounted,"ambiguous mount; retain private fixture")
        if mounted:
            require(owned_mapper(name,token)==device,"cleanup mapper changed")
            observed_unmount(point,device)
        require(not os.path.ismount(point),"mount active")
        if active_fault:
            switch(point,name,token,fault_table,linear)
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
    output["cleanup"]="confirmed"
    return output


def main():
    require(os.environ.get("GITHUB_ACTIONS")=="true" and
            os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and os.getuid()!=0,
            "restricted to unprivileged hosted Linux")
    root=Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    require(ROOT!=root and ROOT not in root.parents and
            not run("git","-C",ROOT,"status","--porcelain"),"unsafe or dirty checkout")
    require(shutil.which("strace") is not None,"strace missing")
    evidence=root/"repository-ledger-readback-eio-evidence"
    evidence.mkdir()
    ledger_id=bytes.fromhex("ab"*32)
    b=Binding("01"*32,"02"*32,"03"*32,65850)
    fixture,_=encode_history(ledger_id,(Record(Kind.INTENT,b),Record(Kind.PREPARED,b)))
    source=evidence/"fixture.bin"
    source.write_bytes(fixture)
    (evidence/"manifest.json").write_text(json.dumps(dict(
        commit=run("git","-C",ROOT,"rev-parse","HEAD"),machine=os.uname().machine,
        kernel=os.uname().release,sdk=run("dotnet","--version"),ledger_id=ledger_id.hex(),
        fixture_sha256=sha(fixture),qualification="same-block-ledger-readback-eio-only"),indent=2),encoding="utf-8")
    try:
        build_log=evidence/"build.log"
        try:
            with build_log.open("x",encoding="utf-8") as log:
                subprocess.run(["dotnet","build",str(LAB/"ChunkShift.Repository.CrashLab.csproj"),"-c","Release"],
                               cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,check=True)
        except subprocess.CalledProcessError:
            print(build_log.read_text(encoding="utf-8",errors="replace"),file=sys.stderr,flush=True)
            raise
        with (evidence/"cases.jsonl").open("x",encoding="utf-8") as out:
            for fault in (False,True):
                out.write(json.dumps(case(root,evidence,source,fixture,ledger_id,fault))+"\n")
                out.flush()
        print("Ledger readback EIO: control and fault PASS; no durability or recovery claim")
    finally:
        with (evidence/"sha256.txt").open("x",encoding="utf-8") as out:
            for p in sorted(evidence.iterdir()):
                if p.is_file() and p.name!="sha256.txt":
                    out.write(f"{digest(p)}  {p.name}\n")


if __name__=="__main__":
    main()
