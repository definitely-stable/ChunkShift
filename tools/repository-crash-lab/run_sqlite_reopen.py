"""Hosted-only restored file-set observation; original fault images immutable."""
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile

from run_sqlite_db_sync_eio import hosted_root,emit,manifest,ROOT
from dm_error_preflight import run
from run_sqlite_db_sync_eio import case as db_case
from run_sqlite_journal_sync_eio import case as journal_case
sys.path.insert(0,str(ROOT/"tools/repository-preflight"))
import protected_ref_sqlite as backend
from audit_protected_ref_sqlite import inspect
from sqlite_reopen_oracle import (SOURCES,DB,J,QUALIFICATION,NONCLAIMS,canonical,need,digest,
    extract,admission,command,expected_reply,io_trace,qualify_trace,prediction)
HERE=Path(__file__).resolve()


def mark(phase):
    data=("CS_REOPEN:"+phase+"\n").encode("ascii")
    need(os.write(1,data)==len(data),"marker write")


def worker(path,probe,binding):
    root=hosted_root()
    need(path==path.resolve(strict=True) and path.name==DB and
         path.parent.name.startswith("chunkshift-reopen-") and path.parent.parent==root and
         probe in ("ro","recover","recovered") and binding in ("exact","changed"),"worker identity")
    mark("entry")
    if probe=="recover":
        need(binding=="exact" and Path(str(path)+"-journal").is_file(),"recovery admission")
        # No BEGIN/UPDATE/INSERT/COMMIT issued by the application.
        # Reading schema with a writable connection permits SQLite's own
        # hot-journal rollback. Do not retry a failed recovery.
        db,cfg=backend.connect(path,readonly=False)
        try:
            count=db.execute("SELECT COUNT(*) FROM operations").fetchone()[0]
            integrity=db.execute("PRAGMA integrity_check").fetchall()
            fk=db.execute("PRAGMA foreign_key_check").fetchall()
            need(count==0 and integrity==[("ok",)] and fk==[],"recovered engine state")
            reply=dict(kind="ENGINE_REOPEN",operations=count,config=cfg)
        finally:
            db.close()
    else:
        reply=backend.operate(path,command(binding))
    mark("returned")
    sys.stdout.buffer.write(canonical(dict(probe=probe,binding=binding,reply=reply))+b"\n")


def snapshot(folder):
    need(all(p.is_file() and not p.is_symlink() for p in folder.iterdir()),"file-set namespace")
    return {p.name:p.read_bytes() for p in sorted(folder.iterdir())}


def probe(root,out,source,kind,binding,files,pinned,origin):
    admission(pinned,origin,files)
    folder=out/(kind+"-"+binding)
    folder.mkdir()
    with tempfile.TemporaryDirectory(prefix="chunkshift-reopen-",dir=root) as work:
        work=Path(work)
        for k,v in files.items():
            (work/k).write_bytes(v)
        need(snapshot(work)==files,"copy bytes")
        emit(folder/"admission.json",dict(origin=origin,probe=kind,binding=binding))
        args=["strace","-ff","-qq","-yy","-s","256",
              "-e","trace=%file,close,write,writev,pwrite64,pwritev,pwritev2,fsync,fdatasync,ftruncate,fcntl,dup,dup2,dup3,read,pread64",
              "-o",str(folder/"trace"),sys.executable,"-B",str(HERE),"--worker",str(work/DB),kind,binding]
        p=subprocess.run(args,cwd=ROOT,capture_output=True,timeout=60,env=dict(os.environ,LC_ALL="C"))
        (folder/"stdout.txt").write_bytes(p.stdout)
        (folder/"stderr.txt").write_bytes(p.stderr)
        traces=list(folder.glob("trace.*"))
        need(p.returncode==0 and not p.stderr and len(traces)==1 and traces[0].suffix[1:].isdigit(),
             "worker/trace result")
        pid=int(traces[0].suffix[1:])
        traces[0].rename(folder/"syscalls.txt")
        after=snapshot(work)
        events=io_trace((folder/"syscalls.txt").read_text(encoding="ascii"),str(work),kind,binding)
        witness=qualify_trace(events,kind,J in files)
        if kind=="recover":
            need(after=={DB:files[DB]},"recovered file set differs")
            need(inspect(work/DB)==prediction()[0],"recovered complete SQL state")
            reply=dict(kind="ENGINE_REOPEN",operations=0,config=dict(journal_mode="delete",
                       synchronous=2,foreign_keys=1,query_only=0,busy_timeout=10000))
        else:
            need(after==files,"read-only file-set mutation")
            reply=expected_reply(source,kind,binding)
        envelope=dict(probe=kind,binding=binding,reply=reply)
        need(p.stdout==b"CS_REOPEN:entry\nCS_REOPEN:returned\n"+canonical(envelope)+b"\n","worker reply")
        for k,v in after.items():
            (folder/("after-"+k)).write_bytes(v)
        row=dict(source=source,probe=kind,binding=binding,pid=pid,directory=str(work),reply=reply,
                 witness=witness,after={k:digest(v) for k,v in sorted(after.items())})
        emit(folder/"result.json",row)
        return after,row


def source_case(root,out,label,native,mode):
    target=out/label
    target.mkdir()
    folder=native/mode
    original=(folder/"unmounted.img").read_bytes()
    expected=(folder/("after.db" if mode=="control" else "before.db")).read_bytes()
    armed=json.loads((folder/"armed.json").read_bytes())
    mapping=(folder/"final-db.fiemap").read_bytes() if label.startswith("journal-") else None
    files,origin=extract(label,original,expected,armed,mapping)
    # Independent e2fsprogs read-only dump on the original image, compare
    # to narrow parser. No -w, mount, journal replay, or filesystem repair.
    for name,value in files.items():
        dest=target/("debugfs-"+name)
        need(repr(str(dest)).startswith("'") and " " not in str(dest),"debugfs path")
        p=subprocess.run(["debugfs","-R","dump /private/"+name+" "+str(dest),
                          str(folder/"unmounted.img")],capture_output=True,timeout=20)
        (target/("debugfs-"+name+".log")).write_bytes(p.stdout+p.stderr)
        need(p.returncode==0 and dest.read_bytes()==value,"debugfs/extent extraction differs")
    need((folder/"unmounted.img").read_bytes()==original,"original image mutated")
    emit(target/"origin.json",origin)
    for k,v in files.items():
        (target/k).write_bytes(v)
    # All wrong-origin, missing, added or altered files rejected before any
    # SQLite probe. Byte-identical files alone are not authenticated origins.
    negatives=0
    wrong=dict(origin,source="journal-fault" if label!="journal-fault" else "db-fault")
    invalid=[(wrong,files),(origin,dict(files,unexpected=b"x")),
             (origin,{k:v for k,v in files.items() if k!=DB}),
             (origin,dict(files,**{DB:bytes([files[DB][0]^1])+files[DB][1:]}))]
    if J in files:
        invalid.extend(((origin,{DB:files[DB]}),
                        (origin,dict(files,**{J:files[J][:-1]+bytes([files[J][-1]^1])}))))
    for candidate,payload in invalid:
        try:
            admission(origin,candidate,payload)
        except AssertionError:
            negatives+=1
        else:
            raise AssertionError("invalid file-set admitted")
    rows=[]
    for binding in ("exact","changed"):
        _,row=probe(root,target,label,"ro",binding,files,origin,origin)
        rows.append(row)
    if label=="db-fault":
        recovered,row=probe(root,target,label,"recover","exact",files,origin,origin)
        rows.append(row)
        # Bind derived file set to the observed recovery output and original
        # image; admit it only to the separate post-recovery RO probes.
        derived=dict(origin,derived_from=digest(canonical(origin)),files={DB:dict(
            sha256=digest(recovered[DB]),size=len(recovered[DB]),blocks=origin["files"][DB]["blocks"])})
        emit(target/"recovered-origin.json",derived)
        for binding in ("exact","changed"):
            _,row=probe(root,target,label,"recovered",binding,recovered,derived,derived)
            rows.append(row)
    need((folder/"unmounted.img").read_bytes()==original and
         all((target/k).read_bytes()==v for k,v in files.items()),"source image/file-set mutation")
    emit(target/"results.json",dict(negative_rejections=negatives,rows=rows))
    return rows,negatives


def main():
    root=hosted_root()
    need(not run("git","-C",ROOT,"status","--porcelain") and
         all(shutil.which(x) for x in ("strace","debugfs","mkfs.ext4","findmnt","dmsetup","losetup")),
         "entry capabilities")
    out=root/"repository-sqlite-reopen"
    out.mkdir()
    try:
        db=sqlite3.connect(":memory:")
        try:
            source_id=db.execute("SELECT sqlite_source_id()").fetchone()[0]
        finally:
            db.close()
        emit(out/"summary.json",dict(commit=run("git","-C",ROOT,"rev-parse","HEAD"),
             machine=os.uname().machine,kernel=os.uname().release,sqlite=sqlite3.sqlite_version,
             sqlite_source_id=source_id,python=sys.version.split()[0],strace=run("strace","-V"),
             qualification=QUALIFICATION,**NONCLAIMS))
        for kind,case in (("db",db_case),("journal",journal_case)):
            native=out/("native-"+kind)
            native.mkdir()
            rows=[case(root,native,mode) for mode in ("control","fault")]
            emit(native/"source-results.json",rows)
        observed=[]
        negatives=0
        for label in SOURCES:
            kind,mode=label.split("-")
            rows,n=source_case(root,out,label,out/("native-"+kind),mode)
            observed.extend(rows)
            negatives+=n
        need(len(observed)==11 and negatives==18,"population")
        emit(out/"results.json",dict(rows=observed,negative_rejections=negatives))
        print("Restored file-set observation: 11 probes and 18 admission rejections")
    finally:
        manifest(out)


if __name__=="__main__":
    if len(sys.argv)==5 and sys.argv[1]=="--worker":
        worker(Path(sys.argv[2]),sys.argv[3],sys.argv[4])
    else:
        need(len(sys.argv)==1,"runner arguments")
        main()
