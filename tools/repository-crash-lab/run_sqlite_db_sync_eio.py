"""Hosted-only native writeback EIO on a disposable SQLite database page."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import queue
import shutil
import signal
import sqlite3
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from hashlib import sha256

from dm_error_preflight import owned_loop, owned_mapper, run, table
from ext4_read_eio_oracle import FIEMAP, error_table
from run_ext4_read_eio import switch
from run_integrated_fsync_eio import switch_live
from run_directory_eio import mount_rw, qualify_mount, observed_unmount

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"tools/repository-preflight"))
import protected_ref_sqlite as backend
from audit_protected_ref_sqlite import inspect
from sqlite_db_sync_eio_oracle import (BLOCK,SIZE,QUALIFICATION,NONCLAIMS,SETUP,COMMAND,PREFIX,
    canonical,need,extent,tables,prediction,trace_events,checkpoint,qualify,reply_expected,page_witness)
HERE=Path(__file__).resolve()


def hosted_root():
    need(sys.platform=="linux" and os.environ.get("GITHUB_ACTIONS")=="true" and
         os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and os.getuid()!=0,
         "restricted to unprivileged GitHub-hosted Linux")
    root=Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    need(ROOT!=root and ROOT not in root.parents,"unsafe fixture root")
    return root


def mark(phase):
    data=("CS_MARK:"+phase+"\n").encode("ascii")
    need(os.write(1,data)==len(data),"marker write")


def worker(path,mode):
    root=hosted_root()
    need(mode in ("control","fault") and path==path.resolve(strict=True) and path.name=="resource.db"
         and path.parent.name=="private" and path.parent.parent.name=="mount"
         and path.parent.parent.parent.name.startswith("chunkshift-sqlite-eio-")
         and path.parent.parent.parent.parent==root and os.path.ismount(path.parent.parent)
         and stat.S_ISREG(path.stat().st_mode),"worker outside owned fixture")
    def hook(phase):
        mark(phase)
        if phase=="before-commit":
            need(sys.stdin.buffer.readline()==b"continue\n","release protocol")
            mark("released")
    mark("entry")
    result=backend.operate(path,COMMAND,hook)
    mark("returned")
    sys.stdout.buffer.write(canonical(dict(command=COMMAND,reply=result))+b"\n")


def fiemap(path,device):
    need(path.stat().st_dev==device.stat().st_rdev,"database device identity")
    buf=bytearray(88)
    struct.pack_into("<QQIIII",buf,0,0,BLOCK,0,0,1,0)
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:
        info=os.fstat(fd)
        need(stat.S_ISREG(info.st_mode) and info.st_dev==device.stat().st_rdev,"FIEMAP identity")
        fcntl.ioctl(fd,FIEMAP,buf,True)
    finally:
        os.close(fd)
    extent(buf)
    return bytes(buf)


def emit(path,value):
    path.write_bytes(canonical(value)+b"\n")


def physical(image,target):
    with image.open("rb") as stream:
        stream.seek(target)
        data=stream.read(BLOCK)
    need(len(data)==BLOCK,"physical block read")
    return data


def parked_trace(folder,child,directory,mode):
    # The marker write has completed before the tracee blocks on stdin.
    # Allow bounded trace-output observation latency, never retry COMMIT.
    limit=time.monotonic()+10
    while time.monotonic()<limit:
        traces=list(folder.glob("trace.*"))
        if len(traces)==1 and traces[0].suffix[1:].isdigit():
            raw=traces[0].read_text(encoding="ascii")
            # A blocking stdin read can leave an unfinished non-target
            # syscall at the end of strace's output. Only complete lines
            # can witness the successful before-commit marker write.
            complete=raw[:raw.rfind("\n")+1]
            if "CS_MARK:before-commit" in complete:
                events=trace_events(complete,directory,mode,partial=True)
                if events and events[-1]==["mark","before-commit"]:
                    checkpoint(events)
                    pid=int(traces[0].suffix[1:])
                    status=Path(f"/proc/{pid}/status").read_text()
                    need(child.poll() is None and os.getpgid(pid)==child.pid and
                         any(l.split()==["TracerPid:",str(child.pid)] for l in status.splitlines()),
                         "parked tracee identity")
                    (folder/"parked.trace").write_text(complete,encoding="ascii")
                    (folder/"tracee.status").write_text(status,encoding="utf-8")
                    return traces[0],pid,events
        time.sleep(0.05)
    raise AssertionError("missing parked trace")


def case(root,out,mode):
    fault=mode=="fault"
    folder=out/mode
    folder.mkdir()
    work=Path(tempfile.mkdtemp(prefix="chunkshift-sqlite-eio-",dir=root))
    image,point=work/"backing.img",work/"mount"
    point.mkdir()
    path=point/"private"/"resource.db"
    token="CHUNKSHIFT-SQLITE-EIO-"+uuid.uuid4().hex
    name=token.lower()
    loop=device=None
    loop_attempted=mapper_attempted=created=mount_attempted=mounted=False
    transition=active_fault=False
    before,target_state=prediction()
    try:
        with image.open("xb") as stream:
            stream.truncate(SIZE)
        loop_attempted=True
        loop=run("sudo","losetup","--find","--show","--nooverlap",image)
        identity=owned_loop(loop,image)
        linear=f"0 {SIZE//512} linear {identity} 0"
        mapper_attempted=True
        run("sudo","dmsetup","create",name,"--uuid",token,"--table",linear)
        created=True
        device=owned_mapper(name,token)
        need(int(run("sudo","blockdev","--getsize64",device))==SIZE,"mapper extent")
        table(name,linear)
        run("sudo","mkfs.ext4","-F","-q","-b",str(BLOCK),"-m","0","-J","size=4",
            "-O","^fast_commit","-e","remount-ro","-E","lazy_itable_init=0,lazy_journal_init=0",device)
        mount_attempted=True
        mount_rw(point,device)
        mounted=True
        qualify_mount(point,device,name,token,folder,"initial")
        run("sudo","chown",f"{os.getuid()}:{os.getgid()}","--",point)
        path.parent.mkdir()
        backend.initialize(path)
        for c in SETUP:
            response=backend.operate(path,c)
            need(response["status"] in ("ACTIVATED","PREPARED") and response["sqlite_error"] is None,"setup")
        need(inspect(path)==before and not Path(str(path)+"-journal").exists(),"initial logical state")
        original=path.read_bytes()
        (folder/"before.db").write_bytes(original)
        buf=fiemap(path,device)
        target=extent(buf)
        (folder/"initial.fiemap").write_bytes(buf)
        linear,failed_table=tables(identity,target)
        need(owned_mapper(name,token)==device and owned_loop(loop,image)==identity,"initial identity")
        observed_unmount(point,device)
        mounted=mount_attempted=False
        prior=physical(image,target)
        need(prior==original[:BLOCK] and original[:16]==b"SQLite format 3\0"
             and original[16:18]==b"\x10\x00" and len(original)%BLOCK==0,"initial physical page")
        (folder/"initial-page.bin").write_bytes(prior)
        # Remount only the clean linear fixture, before any fault activation.
        mount_attempted=True
        mount_rw(point,device)
        mounted=True
        qualify_mount(point,device,name,token,folder,"active")
        need(path.read_bytes()==original and inspect(path)==before and
             extent(fiemap(path,device))==target,"remount fixture differs")
        args=["strace","-ff","-qq","-yy","-s","256",
              "-e","trace=%file,close,write,writev,pwrite64,pwritev,pwritev2,fsync,fdatasync,ftruncate,read,readv,pread64,preadv,preadv2,fcntl,dup,dup2,dup3",
              "-o",str(folder/"trace"),sys.executable,"-B",str(HERE),"--worker",str(path),mode]
        with (folder/"stderr.txt").open("xb") as stderr:
            with subprocess.Popen(args,cwd=ROOT,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                  stderr=stderr,start_new_session=True,env=dict(os.environ,LC_ALL="C")) as child:
                messages=queue.Queue()
                def read_prefix():
                    try:
                        messages.put(b"".join(child.stdout.readline() for _ in PREFIX))
                    except BaseException as exc:
                        messages.put(exc)
                reader=threading.Thread(target=read_prefix,daemon=True)
                reader.start()
                try:
                    prefix=messages.get(timeout=60)
                    reader.join(timeout=5)
                    need(not reader.is_alive() and child.poll() is None and
                         prefix==b"".join(("CS_MARK:"+p+"\n").encode("ascii") for p in PREFIX),"parked worker")
                    trace,pid,parked=parked_trace(folder,child,str(path.parent),mode)
                    parked_buf=fiemap(path,device)
                    need(extent(parked_buf)==target and path.stat().st_size==len(original),"parked extent")
                    (folder/"parked.fiemap").write_bytes(parked_buf)
                    need(owned_loop(loop,image)==identity and owned_mapper(name,token)==device,"fault admission identity")
                    observed=table(name,linear)
                    if fault:
                        transition=True
                        observed=switch_live(point,device,name,token,linear,error_table(identity,target))
                        transition=False
                        active_fault=True
                    active_buf=fiemap(path,device)
                    need(extent(active_buf)==target and child.poll() is None,"active extent/worker")
                    (folder/"armed.fiemap").write_bytes(active_buf)
                    need(observed==(failed_table if fault else linear),"active table")
                    emit(folder/"armed.json",dict(mode=mode,identity=identity,uuid=token,
                         path=str(path),pid=pid,tracer=child.pid,target=target,linear=linear,active=observed))
                    child.stdin.write(b"continue\n")
                    child.stdin.flush()
                    suffix,_=child.communicate(timeout=90)
                    (folder/"stdout.txt").write_bytes(prefix+suffix)
                    need(child.returncode==0 and list(folder.glob("trace.*"))==[trace],"worker exit/trace population")
                finally:
                    if child.poll() is None:
                        os.killpg(child.pid,signal.SIGKILL)
                        child.wait(timeout=30)
                    reader.join(timeout=5)
        trace.rename(folder/"syscalls.txt")
        need((folder/"stderr.txt").read_bytes()==b"","worker stderr")
        # No SQLite read or repair on active fault mapping. Positive only.
        if not fault:
            need(inspect(path)==target_state and not Path(str(path)+"-journal").exists(),"positive logical state")
            (folder/"after.db").write_bytes(path.read_bytes())
        need(owned_mapper(name,token)==device and owned_loop(loop,image)==identity,"unmount identity")
        observed_unmount(point,device)
        mounted=mount_attempted=False
        need(not os.path.ismount(point) and image.stat().st_size==SIZE,"unmounted image")
        shutil.copyfile(image,folder/"unmounted.img")
        restored=table(name,observed)
        if active_fault:
            transition=True
            restored=switch(point,name,token,failed_table,linear)
            transition=False
            active_fault=False
        need(restored==linear,"restored linear table")
        emit(folder/"restored.json",dict(table=restored,unmounted=True))
    finally:
        need(not transition,"ambiguous table transition; quarantine fixture")
        need(not mount_attempted or mounted,"ambiguous mount; quarantine fixture")
        if mounted:
            need(owned_mapper(name,token)==device and owned_loop(loop,image)==identity,"cleanup identity")
            observed_unmount(point,device)
        need(not os.path.ismount(point),"mount active")
        if active_fault:
            need(owned_mapper(name,token)==device and owned_loop(loop,image)==identity,"restore ownership")
            # Preserve a partial fault fixture too, but never read its raw
            # backing while mounted or restore an ambiguous table.
            if not (folder/"unmounted.img").exists():
                need(image.stat().st_size==SIZE,"partial fault image extent")
                shutil.copyfile(image,folder/"unmounted.img")
            switch(point,name,token,failed_table,linear)
        need(not loop_attempted or loop is not None,"ambiguous loop; quarantine")
        need(not mapper_attempted or created,"ambiguous mapper; quarantine")
        if created:
            owned_mapper(name,token)
            need(owned_loop(loop,image)==identity,"cleanup loop identity")
            table(name,linear)
            run("sudo","dmsetup","remove",name)
        if loop is not None:
            owned_loop(loop,image)
            run("sudo","losetup","--detach",loop)
            need(not run("sudo","losetup","--associated",image),"loop still associated")
        image.unlink(missing_ok=True)
        point.rmdir()
        work.rmdir()
    emit(folder/"cleanup.json",dict(unmounted=True,mapper_removed=True,loop_detached=True))
    # Qualify after preservation, so unexpected outcomes keep raw evidence.
    from audit_sqlite_db_sync_eio import audit_case
    return audit_case(folder,mode)


def manifest(root):
    paths={p.relative_to(root).as_posix():p for p in root.rglob("*") if p.is_file() and p.name!="sha256.txt"}
    (root/"sha256.txt").write_text("".join(sha256(p.read_bytes()).hexdigest()+"  "+n+"\n"
                             for n,p in sorted(paths.items())),encoding="ascii",newline="\n")


def main():
    root=hosted_root()
    need(not run("git","-C",ROOT,"status","--porcelain") and
         all(shutil.which(x) for x in ("strace","mkfs.ext4","findmnt","dmsetup","losetup")),"entry capabilities")
    out=root/"repository-sqlite-db-sync-eio"
    out.mkdir()
    try:
        db=sqlite3.connect(":memory:")
        try:
            source=db.execute("SELECT sqlite_source_id()").fetchone()[0]
        finally:
            db.close()
        emit(out/"summary.json",dict(commit=run("git","-C",ROOT,"rev-parse","HEAD"),
             machine=os.uname().machine,kernel=os.uname().release,sqlite=sqlite3.sqlite_version,
             sqlite_source_id=source,python=sys.version.split()[0],strace=run("strace","-V"),
             qualification=QUALIFICATION,capacity=SIZE,block=BLOCK,**NONCLAIMS))
        rows=[case(root,out,mode) for mode in ("control","fault")]
        emit(out/"results.json",rows)
        print(json.dumps(rows,sort_keys=True))
    finally:
        manifest(out)


if __name__=="__main__":
    if len(sys.argv)==4 and sys.argv[1]=="--worker":
        worker(Path(sys.argv[2]),sys.argv[3])
    else:
        need(len(sys.argv)==1,"invalid runner arguments")
        main()
