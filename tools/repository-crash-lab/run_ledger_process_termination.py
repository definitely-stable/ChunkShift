"""Actual SIGKILL on hosted Linux ext4, not a power-loss experiment."""
import json
import os
from pathlib import Path
import queue
import signal
import subprocess
import sys
import tempfile
import threading
import uuid

from dm_error_preflight import owned_loop, owned_mapper, run, table
from directory_eio_oracle import BLOCK, SIZE, SECTORS
from run_directory_eio import mount_rw, qualify_mount, observed_unmount
from integrated_crash_oracle import require, sha
from run import ROOT, LAB, DLL, digest
from ledger_process_termination_oracle import CASES, LEDGER_ID, fixture, checkpoint, observe, verify_image


def case(boundary,parent,device,source,data,evidence):
    parent.mkdir()
    path=parent/"intent.lab"
    require(parent.stat().st_dev==device.stat().st_rdev and not list(parent.iterdir()),
            "private parent admission differs")
    command=["dotnet",str(DLL),"ledger-process-termination",str(source),str(parent),boundary]
    control=boundary=="control"
    with (evidence/(boundary+".stderr")).open("x",encoding="utf-8") as stderr:
        with subprocess.Popen(command,cwd=ROOT,stdout=subprocess.PIPE,stderr=stderr,
                              text=True,encoding="utf-8",start_new_session=True) as child:
            messages=queue.Queue()
            reader=threading.Thread(target=lambda: messages.put(child.stdout.readline()),daemon=True)
            reader.start()
            try:
                line=messages.get(timeout=90)
                reader.join(timeout=5)
                require(not reader.is_alive(),"checkpoint reader still running")
                (evidence/(boundary+"-marker.json")).write_text(line,encoding="utf-8")
                marker=json.loads(line)
                size=checkpoint(marker,boundary,path,child.pid,data)
                if control:
                    code=child.wait(timeout=30)
                    require(code==0,"control failed")
                else:
                    require(child.poll() is None and os.getpgid(child.pid)==child.pid,
                            "child not live in owned process group")
                    # SIGKILL only the actual dotnet child. waitpid's negative
                    # return code proves signal termination, not a managed exit.
                    child.kill()
                    code=child.wait(timeout=30)
                    require(code==-signal.SIGKILL,"wrong termination signal")
                tail=child.stdout.read()
                require(tail=="","unexpected output after checkpoint")
                worker_pid=child.pid
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=30)
                reader.join(timeout=5)
    # A fresh OS process reads the observed bytes before any controller data
    # read, never fsyncs, repairs or opens the ledger for write.
    archived=evidence/(boundary+"-observed.bin")
    inspected=subprocess.run([sys.executable,"-B",str(LAB/"inspect_private_ledger.py"),
                             str(path),str(archived)],cwd=ROOT,capture_output=True,
                            text=True,encoding="utf-8",timeout=30,check=False)
    (evidence/(boundary+"-inspect.json")).write_text(inspected.stdout,encoding="utf-8")
    (evidence/(boundary+"-inspect.stderr")).write_text(inspected.stderr,encoding="utf-8")
    require(inspected.returncode==0,"fresh diagnostic failed")
    row=json.loads(inspected.stdout)
    inspector_pid=row.pop("pid")
    require(type(inspector_pid) is int and inspector_pid>0 and inspector_pid!=worker_pid,
            "fresh inspector PID differs")
    actual=archived.read_bytes() if archived.exists() else None
    verify_image(actual,size,data,row)
    require(observe(path)==actual and source.read_bytes()==data,
            "post-inspection file or fixture changed")
    require([p.name for p in parent.iterdir()]==([] if actual is None else ["intent.lab"]),
            "unexpected private directory entry")
    return dict(boundary=boundary,worker_pid=worker_pid,inspector_pid=inspector_pid,
                exit_code=code,marker=marker,inspection=row,outcome="pass")


def main():
    require(os.environ.get("GITHUB_ACTIONS")=="true" and
            os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and os.getuid()!=0,
            "restricted to unprivileged hosted Linux")
    root=Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    require(ROOT!=root and ROOT not in root.parents and
            not run("git","-C",ROOT,"status","--porcelain"),"unsafe or dirty checkout")
    evidence=root/"repository-ledger-process-termination-evidence"
    evidence.mkdir()
    data=fixture()
    source=evidence/"fixture.bin"
    source.write_bytes(data)
    (evidence/"manifest.json").write_text(json.dumps(dict(
        commit=run("git","-C",ROOT,"rev-parse","HEAD"),machine=os.uname().machine,
        kernel=os.uname().release,sdk=run("dotnet","--version"),ledger_id=LEDGER_ID.hex(),
        fixture_sha256=sha(data),qualification="ledger-process-termination-only",
        boundaries=CASES),indent=2),encoding="utf-8")
    work=Path(tempfile.mkdtemp(prefix="chunkshift-ledger-process-",dir=root))
    image,point=work/"backing.img",work/"mount"
    point.mkdir()
    token="CHUNKSHIFT-LCRASH-"+uuid.uuid4().hex
    name=token.lower()
    loop=device=None
    loop_attempted=mapper_attempted=created=mount_attempted=mounted=False
    rows=[]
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
        loop_attempted=True
        loop=run("sudo","losetup","--find","--show","--nooverlap",image)
        identity=owned_loop(loop,image)
        linear=f"0 {SECTORS} linear {identity} 0"
        mapper_attempted=True
        run("sudo","dmsetup","create",name,"--uuid",token,"--table",linear)
        created=True
        device=owned_mapper(name,token)
        require(int(run("sudo","blockdev","--getsize64",device))==SIZE,"mapper extent")
        table(name,linear)
        run("sudo","mkfs.ext4","-F","-q","-b",str(BLOCK),"-m","0","-J","size=4",
            "-O","^fast_commit","-e","remount-ro","-E","lazy_itable_init=0,lazy_journal_init=0",device)
        mount_attempted=True
        mount_rw(point,device)
        mounted=True
        qualify_mount(point,device,name,token,evidence,"ledger")
        run("sudo","chown",f"{os.getuid()}:{os.getgid()}","--",point)
        for boundary in CASES:
            rows.append(case(boundary,point/boundary,device,source,data,evidence))
        observed_unmount(point,device)
        mounted=mount_attempted=False
    finally:
        try:
            require(not mount_attempted or mounted,"ambiguous mount; retain fixture")
            if mounted:
                require(owned_mapper(name,token)==device,"cleanup mapper changed")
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
                    if p.is_file() and p.name!="sha256.txt":
                        out.write(f"{digest(p)}  {p.name}\n")
    require(len(rows)==len(CASES)==27,"incomplete matrix")
    print("Ledger process termination: 26/26 SIGKILL cuts and one control PASS")


if __name__=="__main__":
    main()
