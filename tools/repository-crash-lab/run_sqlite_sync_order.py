#!/usr/bin/env python3
"""Trace the actual protected-ref backend on disposable paired fixtures."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import shutil
import sqlite3
import subprocess
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"repository-preflight"))
import protected_ref_sqlite as backend
from audit_protected_ref_sqlite import inspect
from sqlite_sync_plan import plan, prediction, markers, MODES, COMMITS, QUALIFICATION, NONCLAIMS
from sqlite_sync_oracle import parse_trace, qualify, need

HERE = Path(__file__).resolve()


def mark(phase):
    data = ("CS_MARK:"+phase+"\n").encode("ascii")
    need(os.write(1,data)==len(data),"short worker marker")


def source_id():
    db=sqlite3.connect(":memory:")
    try:
        return db.execute("SELECT sqlite_source_id()").fetchone()[0]
    finally:
        db.close()


def worker(path, mode, raw):
    cmd=backend.decode(raw.encode("ascii"))
    mark("entry")
    result=backend.operate(path,cmd,mark,synchronous=mode)
    mark("returned")
    sys.stdout.buffer.write(backend.wire(dict(reply=result,sqlite_source_id=source_id()))+b"\n")


def output(args):
    return subprocess.check_output(args,text=True,timeout=20).strip()


def write_manifest(out):
    files=(p for p in out.rglob("*") if p.is_file() and p.name!="sha256.txt")
    with (out/"sha256.txt").open("x",encoding="ascii",newline="\n") as f:
        for path in sorted(files,key=lambda p:p.relative_to(out).as_posix()):
            f.write(sha256(path.read_bytes()).hexdigest()+"  "+path.relative_to(out).as_posix()+"\n")


def run(out):
    out.mkdir(parents=True,exist_ok=False)
    need(platform.system()=="Linux" and shutil.which("strace") is not None, "Linux strace required")
    evidence=out/"cases"
    evidence.mkdir()
    rows=[]
    source=source_id()
    with tempfile.TemporaryDirectory(prefix="chunkshift-order-") as work:
        root=Path(work).resolve()
        fs=json.loads(output(["findmnt","-J","-T",str(root),"-o","FSTYPE,SOURCE,TARGET,OPTIONS"]))
        for mode in MODES:
            for label,setup,cmd in plan():
                name=mode.lower()+"-"+label
                folder=root/name
                folder.mkdir()
                archive=evidence/name
                archive.mkdir()
                path=folder/"resource.db"
                journal=Path(str(path)+"-journal")
                backend.initialize(path)
                for command in setup:
                    reply=backend.operate(path,command)
                    need(reply["status"] in COMMITS and reply["sqlite_error"] is None,"setup")
                before,target,status=prediction(setup,cmd)
                need(inspect(path)==before and not journal.exists(),"before state")
                shutil.copyfile(path,archive/"before.db")
                prefix=archive/"syscalls"
                proc=subprocess.run(["strace","-ff","-qq","-yy","-s","256",
                    "-e","trace=%file,close,write,writev,pwrite64,pwritev,pwritev2,fsync,fdatasync,ftruncate",
                    "-o",str(prefix),sys.executable,"-B",str(HERE),"--worker",str(path),mode,
                    backend.wire(cmd).decode("ascii")],capture_output=True,timeout=30)
                (archive/"stdout.txt").write_bytes(proc.stdout)
                (archive/"stderr.txt").write_bytes(proc.stderr)
                need(proc.returncode==0 and not proc.stderr,"trace worker failed: "+name)
                traces=list(archive.glob("syscalls.*"))
                need(len(traces)==1 and traces[0].suffix[1:].isdigit(),"single trace worker")
                pid=int(traces[0].suffix[1:])
                traces[0].rename(archive/"syscalls.txt")
                lines=proc.stdout.splitlines()
                expected_marks=markers(cmd,status)
                need(lines[:-1]==[("CS_MARK:"+p).encode("ascii") for p in expected_marks],"worker markers")
                envelope=backend.decode(lines[-1])
                expected_reply=dict(status=status,sqlite_error=None,error_stage=None,
                    config=dict(journal_mode="delete",synchronous=2 if mode=="FULL" else 3,
                                foreign_keys=1,query_only=int(cmd["mode"]=="reconcile"),busy_timeout=10000))
                need(envelope==dict(reply=expected_reply,sqlite_source_id=source),"worker reply")
                raw=(archive/"syscalls.txt").read_text(encoding="ascii")
                events=parse_trace(raw,str(folder))
                counts=qualify(events,mode,expected_marks,status in COMMITS,cmd)
                need(not journal.exists() and inspect(path)==target,"after state")
                shutil.copyfile(path,archive/"after.db")
                if status not in COMMITS:
                    need((archive/"before.db").read_bytes()==(archive/"after.db").read_bytes(),"noncommit bytes")
                rows.append(dict(name=name,mode=mode,label=label,directory=str(folder),pid=pid,
                                 setup=setup,command=cmd,before=before,after=target,reply=envelope,
                                 events=events,counts=counts,**NONCLAIMS))
    need(len(rows)==28,"frozen population")
    (out/"cases.jsonl").write_bytes(b"".join(backend.wire(r)+b"\n" for r in rows))
    summary=dict(commit=output(["git","rev-parse","HEAD"]),qualification=QUALIFICATION,
                 system=platform.system(),machine=platform.machine(),kernel=platform.release(),
                 python=platform.python_version(),sqlite=sqlite3.sqlite_version,sqlite_source_id=source,
                 strace=output(["strace","-V"]),filesystem=fs,rows=len(rows),pairs=len(plan()),
                 commits=sum(r["reply"]["reply"]["status"] in COMMITS for r in rows),
                 post_unlink_directory_syncs=sum(r["counts"]["post_unlink_directory_syncs"] for r in rows),
                 **NONCLAIMS)
    (out/"summary.json").write_bytes(backend.wire(summary)+b"\n")
    write_manifest(out)
    print(json.dumps(summary,sort_keys=True))


if __name__=="__main__":
    if len(sys.argv)>1 and sys.argv[1]=="--worker":
        worker(Path(sys.argv[2]),sys.argv[3],sys.argv[4])
    else:
        p=argparse.ArgumentParser()
        p.add_argument("--output",required=True,type=Path)
        run(p.parse_args().output)
