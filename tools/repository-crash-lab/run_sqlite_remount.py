"""Remount disposable copies of cleanly unmounted native fault images."""
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile

from dm_error_preflight import owned_loop,run
from run_sqlite_db_sync_eio import hosted_root,emit,manifest,ROOT,case as db_case
from run_sqlite_journal_sync_eio import case as journal_case
from run_ext4_read_eio import unmount
from run_sqlite_reopen import mark,snapshot
sys.path.insert(0,str(ROOT/"tools/repository-preflight"))
import protected_ref_sqlite as backend
from audit_protected_ref_sqlite import inspect
from sqlite_reopen_oracle import command
from sqlite_remount_oracle import (SOURCES,DB,J,SIZE,QUALIFICATION,NONCLAIMS,canonical,need,digest,
    extract,admission,prediction,phases,probes,mount_record,probe_result,image_result)
HERE=Path(__file__).resolve()


def worker(path,kind,binding):
    root=hosted_root()
    point=path.parent.parent
    need(path==path.resolve(strict=True) and path.name==DB and path.parent.name=="private" and
         point.name=="mount" and point.parent.name.startswith("chunkshift-remount-") and
         point.parent.parent==root and os.path.ismount(point) and
         path.stat().st_dev==point.stat().st_dev and stat.S_ISREG(path.stat().st_mode) and
         (kind,binding) in tuple(p for phase in ("initial-ro","engine-rw","final-ro") for p in probes(phase)),
         "worker identity")
    need(bool(os.statvfs(point).f_flag & os.ST_RDONLY)==(kind!="recover"),"worker mount mode")
    mark("entry")
    if kind=="recover":
        need(binding=="exact" and Path(str(path)+"-journal").is_file(),"recovery admission")
        db,cfg=backend.connect(path,readonly=False)
        try:
            count=db.execute("SELECT COUNT(*) FROM operations").fetchone()[0]
            need(count==0 and db.execute("PRAGMA integrity_check").fetchall()==[("ok",)] and
                 db.execute("PRAGMA foreign_key_check").fetchall()==[],"recovered SQL state")
            reply=dict(kind="ENGINE_REOPEN",operations=count,config=cfg)
        finally:
            db.close()
    else:
        reply=backend.operate(path,command(binding))
    mark("returned")
    sys.stdout.buffer.write(canonical(dict(probe=kind,binding=binding,reply=reply))+b"\n")


def observe_mount(point,loop,image,identity,phase):
    device=Path(loop)
    need(owned_loop(loop,image)==identity and os.path.ismount(point) and
         point.stat().st_dev==device.stat().st_rdev,"owned mounted loop")
    raw=json.loads(run("findmnt","-J","--mountpoint",point,"-o","SOURCE,FSTYPE,OPTIONS,TARGET"))
    fs=raw["filesystems"]
    need(len(fs)==1 and fs[0]["target"]==str(point) and fs[0]["source"]==loop,"mount source")
    row=dict(mode="rw" if phase=="engine-rw" else "ro",loop=loop,loop_identity=identity,
             backing=str(image),mountpoint=str(point),device=device.stat().st_rdev,
             root_device=point.stat().st_dev,source=fs[0]["source"],fstype=fs[0]["fstype"],
             options=fs[0]["options"],effective=(Path("/proc/fs/ext4")/device.name/"options").read_text(),
             block_ro=int(run("sudo","blockdev","--getro",loop)),
             statvfs_ro=bool(os.statvfs(point).f_flag & os.ST_RDONLY),
             capacity=int(run("sudo","blockdev","--getsize64",loop)))
    mount_record(row,phase)
    return row


def files_at(point,device):
    p=point/"private"
    need(not p.is_symlink() and p.is_dir() and p.stat().st_dev==device,"private directory")
    for f in p.iterdir():
        st=f.lstat()
        need(stat.S_ISREG(st.st_mode) and st.st_dev==device and st.st_nlink==1,"private regular file")
    return snapshot(p)


def probe(point,out,source,kind,binding,files,device):
    folder=out/(kind+"-"+binding)
    folder.mkdir()
    need(files_at(point,device)==files,"mounted pre-probe file set")
    directory=point/"private"
    args=["strace","-ff","-qq","-yy","-s","256",
          "-e","trace=%file,close,write,writev,pwrite64,pwritev,pwritev2,fsync,fdatasync,ftruncate,fcntl,dup,dup2,dup3,read,pread64",
          "-o",str(folder/"trace"),sys.executable,"-B",str(HERE),"--worker",str(directory/DB),kind,binding]
    p=subprocess.run(args,cwd=ROOT,capture_output=True,timeout=60,env=dict(os.environ,LC_ALL="C"))
    (folder/"stdout.txt").write_bytes(p.stdout)
    (folder/"stderr.txt").write_bytes(p.stderr)
    traces=list(folder.glob("trace.*"))
    need(p.returncode==0 and not p.stderr and len(traces)==1 and traces[0].suffix[1:].isdigit(),"worker/trace")
    pid=int(traces[0].suffix[1:])
    traces[0].rename(folder/"syscalls.txt")
    reply,expected,witness=probe_result((folder/"syscalls.txt").read_text(encoding="ascii"),
                                        str(directory),source,kind,binding,files)
    after=files_at(point,device)
    need(after==expected,"mounted post-probe file set")
    if kind=="recover":
        need(inspect(directory/DB)==prediction()[0],"independent recovered SQL state")
    envelope=dict(probe=kind,binding=binding,reply=reply)
    need(p.stdout==b"CS_REOPEN:entry\nCS_REOPEN:returned\n"+canonical(envelope)+b"\n","worker reply")
    for k,v in after.items():
        (folder/("after-"+k)).write_bytes(v)
    row=dict(source=source,probe=kind,binding=binding,pid=pid,directory=str(directory),
             reply=reply,witness=witness,after={k:digest(v) for k,v in sorted(after.items())})
    emit(folder/"result.json",row)
    return after,row


def phase_case(work,out,source,phase,before,files):
    image,point=work/"clone.img",work/"mount"
    folder=out/phase
    folder.mkdir()
    need(not os.path.ismount(point) and not list(point.iterdir()) and
         image.is_file() and not image.is_symlink() and image.stat().st_nlink==1 and
         image.read_bytes()==before and not run("sudo","losetup","--associated",image),
         "unmounted, unattached clone admission")
    ro=phase!="engine-rw"
    loop=None
    loop_attempted=mount_attempted=mounted=False
    identity=None
    try:
        loop_attempted=True
        args=["sudo","losetup","--find","--show","--nooverlap"]
        if ro:
            args.append("--read-only")
        loop=run(*args,image)
        identity=owned_loop(loop,image)
        need(int(run("sudo","blockdev","--getro",loop))==int(ro),"loop read-only state")
        options="ro,noload,nodev,nosuid,noexec,noatime" if ro else (
            "rw,nodev,nosuid,noexec,noatime,errors=remount-ro,commit=600")
        mount_attempted=True
        run("sudo","mount","-t","ext4","-o",options,loop,point)
        mounted=True
        row=observe_mount(point,loop,image,identity,phase)
        emit(folder/"mount.json",row)
        need(files_at(point,row["device"])==files,"mounted namespace differs")
        current=files
        rows=[]
        for kind,binding in probes(phase):
            current,result=probe(point,folder,source,kind,binding,current,row["device"])
            rows.append(result)
        final=observe_mount(point,loop,image,identity,phase)
        need(final==row,"mount identity/policy changed")
        emit(folder/"pre-unmount.json",final)
        unmount(point,Path(loop),ro)
        mounted=mount_attempted=False
    finally:
        need(not mount_attempted or mounted,"ambiguous mount; retain clone")
        if mounted:
            need(identity is not None and owned_loop(loop,image)==identity,"cleanup ownership")
            # Refuse forced/lazy unmount or a mode change that has not been
            # qualified; leave an ambiguous fixture for runner disposal.
            unmount(point,Path(loop),ro)
        need(not os.path.ismount(point),"mount active")
        need(not loop_attempted or (loop is not None and identity is not None),"ambiguous loop; retain clone")
        if loop is not None:
            need(owned_loop(loop,image)==identity,"cleanup loop ownership")
            run("sudo","losetup","--detach",loop)
            need(not run("sudo","losetup","--associated",image),"loop still associated")
        if image.is_file():
            shutil.copyfile(image,folder/"unmounted.img")
    after=(folder/"unmounted.img").read_bytes()
    final,witness=image_result(source,phase,before,after,files)
    need(current==final,"mounted and physical file sets differ")
    result=dict(phase=phase,rows=rows,image=witness,cleanup=dict(unmounted=True,loop_detached=True))
    emit(folder/"result.json",result)
    return after,final,result


def source_case(root,out,source,native):
    folder=out/source
    folder.mkdir()
    original_path=native/"unmounted.img"
    original=original_path.read_bytes()
    expected=(native/("after.db" if source.endswith("-control") else "before.db")).read_bytes()
    armed=json.loads((native/"armed.json").read_bytes())
    mapping=(native/"final-db.fiemap").read_bytes() if source.startswith("journal-") else None
    files,origin=extract(source,original,expected,armed,mapping)
    admission(origin,origin,files)
    emit(folder/"origin.json",origin)
    work=Path(tempfile.mkdtemp(prefix="chunkshift-remount-",dir=root))
    image=work/"clone.img"
    point=work/"mount"
    point.mkdir()
    with image.open("xb") as stream:
        need(stream.write(original)==len(original),"clone write")
        stream.flush()
        os.fsync(stream.fileno())
    need(image.read_bytes()==original and image.stat().st_nlink==1,"clone bytes/identity")
    current=original
    rows=[]
    for phase in phases(source):
        current,files,row=phase_case(work,folder,source,phase,current,files)
        rows.append(row)
    need(original_path.read_bytes()==original and not os.path.ismount(point) and
         not run("sudo","losetup","--associated",image),"source immutability/cleanup")
    image.unlink()
    point.rmdir()
    work.rmdir()
    emit(folder/"results.json",rows)
    return rows


def main():
    root=hosted_root()
    need(not run("git","-C",ROOT,"status","--porcelain") and
         all(shutil.which(x) for x in ("strace","mkfs.ext4","findmnt","dmsetup","losetup","blockdev")),"entry capabilities")
    out=root/"repository-sqlite-remount"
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
        for source in SOURCES:
            kind,mode=source.split("-")
            observed.extend(source_case(root,out,source,out/("native-"+kind)/mode))
        need(len(observed)==6 and sum(len(r["rows"]) for r in observed)==11,"population")
        emit(out/"results.json",observed)
        print("Clean image remount: 6 attachments, 11 probes")
    finally:
        manifest(out)


if __name__=="__main__":
    if len(sys.argv)==5 and sys.argv[1]=="--worker":
        worker(Path(sys.argv[2]),sys.argv[3],sys.argv[4])
    else:
        need(len(sys.argv)==1,"runner arguments")
        main()
