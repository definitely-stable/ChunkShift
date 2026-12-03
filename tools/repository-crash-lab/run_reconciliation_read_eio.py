"""Hosted-only observer data-block read EIO on NEW clean disposable ext4 images."""
import ctypes
import fcntl
import json
import mmap
import re
import os
from pathlib import Path
import shutil
import signal
import subprocess
import struct
import sys
import tempfile
import uuid

from dm_error_preflight import owned_loop, owned_mapper, run, table
from ext4_read_eio_oracle import BLOCK, SIZE, FIEMAP, error_table
from run_ext4_read_eio import mount, unmount, switch
from ledger_fsync_eio_oracle import extent_zero
from integrated_crash_oracle import require, sha
from private_anchor_io import Identity, inode, open_dir, owned
from lease_lifetime_cases import assert_no_children, enable_subreaper, contend
from reconciliation_read_eio_oracle import ROLES, witness, check_result, geometry_name, check_emitted
from run import ROOT, LAB, digest
from intent_framing import encode_history
from intent_model import Binding, Kind, Record
from anchor_framing import Record as AnchorRecord, encode as encode_anchor


def extents_at(parent,evidence,target_label,phase):
    result={}
    for n in ROLES:
        buffer=bytearray(88)
        struct.pack_into("<QQIIII",buffer,0,0,BLOCK,0,0,1,0)
        with owned(os.open(parent/n,os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW)) as fd:
            fcntl.ioctl(fd,FIEMAP,buffer,True)
        result[n]=extent_zero(buffer)
        with (evidence/geometry_name(target_label,phase,n)).open("xb") as out:
            out.write(buffer)
    require(len(set(result.values()))==2,"overlapping file extents")
    return result


def cold(path, size):
    with owned(os.open(path, os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW)) as fd:
        require(os.fstat(fd).st_size == size, "cache extent differs")
        os.posix_fadvise(fd,0,0,os.POSIX_FADV_DONTNEED)
        page=os.sysconf("SC_PAGE_SIZE")
        require(page>=size,"unexpected page size")
        vector=(ctypes.c_ubyte*1)()
        libc=ctypes.CDLL(None,use_errno=True)
        libc.mincore.argtypes=[ctypes.c_void_p,ctypes.c_size_t,ctypes.POINTER(ctypes.c_ubyte)]
        libc.mincore.restype=ctypes.c_int
        with mmap.mmap(fd,size,access=mmap.ACCESS_COPY) as mapping:
            address=ctypes.c_char.from_buffer(mapping)
            try:
                require(libc.mincore(ctypes.addressof(address),size,vector)==0,"mincore failed")
            finally:
                del address
        require(not vector[0]&1,"target page still resident; no fallback")
        return dict(page_bytes=page,vector=list(vector),target_resident=False)


def observe(parent,evidence,label,target,fault,images,*, activate=None):
    dev,ino=inode(parent.stat())
    mount_info=run("findmnt","--noheadings","--output","FSTYPE,OPTIONS","--target",parent)
    (evidence/(label+"-mount.txt")).write_text(mount_info+"\n",encoding="utf-8")
    fs,opts=mount_info.split(None,1)
    require(fs=="ext4" and {"ro","noatime"}<=set(opts.split(",")),"unsafe observation mount")
    cache={n:cold(parent/n,len(data)) for n,data in images.items()}
    (evidence/(label+"-cache.json")).write_text(json.dumps(cache),encoding="utf-8")
    prefix=evidence/(label+"-trace")
    args=["strace","-ff","-ttt","-yy","-x","-s","4096","-qq",
          "-e","trace=openat,read,close,flock,write,fsync,fdatasync,renameat,renameat2,unlinkat",
          "-o",str(prefix),sys.executable,"-B",str(LAB/("reconciliation_observer_checkpoint.py" if activate is not None else "reconciliation_observer.py")),
          str(parent),str(evidence),label,str(dev),str(ino),"cd"*32,"ab"*32]
    # Reject pre-existing observer outputs before launching the tracee.
    check_emitted(evidence,label,True)
    assert_no_children(evidence,label+"-before")
    checkpoint_line=barrier=None
    if activate is not None:
        from reconciliation_second_snapshot import parked
        code,stdout,stderr,checkpoint_line,barrier=parked(
            args,parent,evidence,label,images,activate,cold)
    else:
        with subprocess.Popen(args,cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                              text=True,encoding="utf-8",start_new_session=True,close_fds=True) as child:
            try:
                stdout,stderr=child.communicate(timeout=90)
            finally:
                if child.poll() is None:
                    os.killpg(child.pid,signal.SIGKILL)
                    child.wait(timeout=30)
        code=child.returncode
    assert_no_children(evidence,label+"-after")
    (evidence/(label+".stdout")).write_text(stdout,encoding="utf-8")
    (evidence/(label+".stderr")).write_text(stderr,encoding="utf-8")
    check_result(code,stdout,stderr,fault)
    traces={p.suffix[1:]:p.read_text(encoding="utf-8") for p in evidence.glob(label+"-trace.*")}
    syscalls=witness(traces,parent,target,fault,images,checkpoint_line=checkpoint_line,
                     result_line=stdout if barrier is not None else None,
                     pipes=barrier["pipes"] if barrier is not None else None)
    if barrier is not None:
        require(barrier['marker']['pid']==syscalls['pid'] and barrier['marker']['lease_fd']==syscalls['lease_fd'],
                'checkpoint trace identity differs')
    fdinfo=(evidence/(label+"-fdinfo.txt")).read_text()
    lock=re.search(r"FLOCK\s+ADVISORY\s+WRITE\s+(\d+)\s+([0-9a-f]+):([0-9a-f]+):(\d+)\s+0 EOF",fdinfo)
    flags=re.search(r"^flags:\s+([0-7]+)$",fdinfo,re.M)
    number=re.search(r"^ino:\s+(\d+)$",fdinfo,re.M)
    require(lock is not None and flags is not None and number is not None and
            int(lock[1])==syscalls["pid"] and
            (int(lock[2],16),int(lock[3],16),int(lock[4]))==(os.major(dev),os.minor(dev),ino) and
            int(number[1])==ino and bool(int(flags[1],8)&os.O_CLOEXEC),"lease witness differs")
    held=json.loads((evidence/(label+"-held-contender.json")).read_text())
    require(held==dict(returncode=23,stdout="blocked\n",stderr=""),"blocked contender differs")
    row=None
    check_emitted(evidence,label,fault)
    if not fault:
        row=json.loads(stdout)
        require(row["pid"]==syscalls["pid"] and row["lease_fd"]==syscalls["lease_fd"] and
                row["directory_inode"]==[dev,ino] and row["verdict"]=="EXACT_OBSERVED_ONLY" and
                row["authority"]=="NONE" and row["lease_closed"] is True and row["stable_twice"] is True and
                row["cloexec"] is True and row["contention"]=="blocked" and
                row["names"]==list(ROLES) and row["temp_name"] is None,"control receipt differs")
        for role,n in zip(("anchor","ledger"),ROLES):
            data=images[n]
            require((evidence/(label+"-"+role+".bin")).read_bytes()==data and
                    row["files"][role]==dict(bytes=len(data),sha256=sha(data),
                                             inode=list(inode((parent/n).stat()))),"control bytes differ")
        require(row["files"]["temp"] is None,"unexpected temp")
    final=contend(parent,evidence,label+"-final","acquired")
    result=dict(observer=row,syscalls=syscalls,cache=cache,returncode=code,
                final_contention=final,authority="NONE")
    if barrier is not None:
        result['barrier']=barrier
    return result


def case(root,evidence,images,target,*,second_snapshot=False):
    label=target.split(".")[0]
    work=Path(tempfile.mkdtemp(prefix="chunkshift-observer-read-",dir=root))
    image,point=work/"backing.img",work/"mount"
    point.mkdir()
    token="CHUNKSHIFT-OREAD-"+uuid.uuid4().hex
    name=token.lower()
    loop=device=None
    loop_attempted=mapper_attempted=created=mount_attempted=False
    mount_mode=None
    unmount_attempted=transition=active_fault=subreaper=False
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
        require(int(run("sudo","blockdev","--getsize64",device))==SIZE,"mapper extent")
        table(name,linear)
        run("sudo","mkfs.ext4","-F","-q","-b",str(BLOCK),"-m","0","-J","size=4",
            "-O","^fast_commit","-e","remount-ro","-E","lazy_itable_init=0,lazy_journal_init=0",device)
        mount_attempted=True
        mount(point,device,False)
        mount_mode=False
        run("sudo","chown",f"{os.getuid()}:{os.getgid()}","--",point)
        parent=point/"private"
        parent.mkdir(mode=0o700)
        for n,data in images.items():
            with (parent/n).open("xb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        with owned(open_dir(parent)) as fd:
            os.fsync(fd)
        with owned(open_dir(point)) as fd:
            os.fsync(fd)
        extents=extents_at(parent,evidence,label,"prepared")
        unmount_attempted=True
        unmount(point,device,False)
        mount_mode=None
        mount_attempted=unmount_attempted=False
        backing=image.read_bytes()
        baseline=sha(backing)
        require(len(backing)==SIZE,"backing extent")
        (evidence/(label+"-backing-before.img")).write_bytes(backing)
        for n,data in images.items():
            block=backing[extents[n]:extents[n]+BLOCK]
            require(block[:len(data)]==data,"physical payload differs")
            (evidence/(label+"-before-"+n+".bin")).write_bytes(block)
        del backing
        assert_no_children(evidence,label+"-before-subreaper")
        enable_subreaper()
        subreaper=True
        assert_no_children(evidence,label+"-after-subreaper")
        mount_attempted=True
        mount(point,device,True)
        mount_mode=True
        require(extents_at(parent,evidence,label,"control")==extents,"control extents differ")
        control=observe(parent,evidence,label+"-control",target,False,images,
                        activate=(lambda: table(name,linear)) if second_snapshot else None)
        unmount_attempted=True
        unmount(point,device,True)
        mount_mode=None
        mount_attempted=unmount_attempted=False
        controlled=image.read_bytes()
        control_digest=sha(controlled)
        require(len(controlled)==SIZE and control_digest==baseline,"control changed backing")
        (evidence/(label+"-backing-after-control.img")).write_bytes(controlled)
        del controlled
        fault=error_table(identity,extents[target])
        (evidence/(label+"-planned-table.txt")).write_text(fault+"\n")
        if second_snapshot:
            from reconciliation_second_snapshot import switch_live_readonly
            mount_attempted=True
            mount(point,device,True)
            mount_mode=True
            require(extents_at(parent,evidence,label,"fault")==extents,"pre-fault extents differ")
            def activate():
                nonlocal transition,active_fault,active
                transition=True
                active=switch_live_readonly(point,device,name,token,linear,fault)
                transition=False
                active_fault=True
                (evidence/(label+"-active-table.txt")).write_text(active+"\n")
                # Same FIEMAP identities after the live transition.
                require(extents_at(parent,evidence,label,"active")==extents,"active extents differ")
                return active
            active=None
            failure=observe(parent,evidence,label+"-fault",target,True,images,activate=activate)
            require(active_fault and active is not None,"fault not activated")
        else:
            transition=True
            active=switch(point,name,token,linear,fault)
            transition=False
            active_fault=True
            (evidence/(label+"-active-table.txt")).write_text(active+"\n")
            mount_attempted=True
            mount(point,device,True)
            mount_mode=True
            require(extents_at(parent,evidence,label,"fault")==extents,"fault extents differ")
            failure=observe(parent,evidence,label+"-fault",target,True,images)
        unmount_attempted=True
        unmount(point,device,True)
        mount_mode=None
        mount_attempted=unmount_attempted=False
        after=image.read_bytes()
        fault_digest=sha(after)
        require(len(after)==SIZE and fault_digest==baseline,"fault changed backing")
        (evidence/(label+"-backing-after-fault.img")).write_bytes(after)
        for n in ROLES:
            block=after[extents[n]:extents[n]+BLOCK]
            require(block==(evidence/(label+"-before-"+n+".bin")).read_bytes(),"physical block changed")
            (evidence/(label+"-after-"+n+".bin")).write_bytes(block)
        del after
        transition=True
        restored=switch(point,name,token,fault,linear)
        transition=active_fault=False
        restored_digest=digest(image)
        require(restored_digest==baseline,"restore changed backing")
        # No remount of this failed observation image after restoring mapping.
        row=dict(target=target,extents=extents,block=BLOCK,backing_sha256=baseline,
                 backing_digests=dict(before=baseline,after_control=control_digest,
                                      after_fault=fault_digest,after_restore=restored_digest),
                 linear=linear,fault_table=active,restored_table=restored,
                 control=control,failure=failure,authority="NONE",outcome="pass")
    finally:
        if subreaper:
            assert_no_children(evidence,label+"-cleanup-before")
        require(not transition,"ambiguous table transition; retain fixture")
        require(not mount_attempted or mount_mode is not None,"ambiguous mount; retain fixture")
        if mount_mode is not None:
            require(not unmount_attempted,"ambiguous unmount; retain fixture")
            require(owned_mapper(name,token)==device,"cleanup mapper changed")
            unmount(point,device,mount_mode)
        require(not os.path.ismount(point),"mount active")
        require(not loop_attempted or loop is not None,"ambiguous loop; retain fixture")
        require(not mapper_attempted or created,"ambiguous mapper; retain fixture")
        if active_fault:
            switch(point,name,token,fault,linear)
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
    row["cleanup"]="confirmed"
    return row


def main(*,second_snapshot=False):
    require(os.environ.get("GITHUB_ACTIONS")=="true" and
            os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and os.getuid()!=0,"hosted only")
    root=Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    require(ROOT!=root and ROOT not in root.parents and
            not run("git","-C",ROOT,"status","--porcelain"),"unsafe checkout")
    require(shutil.which("strace") is not None,"strace missing")
    evidence=root/("repository-reconciliation-second-eio-evidence" if second_snapshot else "repository-reconciliation-read-eio-evidence")
    evidence.mkdir()
    identity=Identity(bytes.fromhex("cd"*32),bytes.fromhex("ab"*32))
    data,anchor=encode_history(identity.ledger,(Record(Kind.INTENT,Binding("01"*32,"02"*32,"03"*32,65850)),))
    images={"anchor.lab":encode_anchor(AnchorRecord(identity,anchor)),"intent.lab":data}
    for n,b in images.items():
        (evidence/("fixture-"+n+".bin")).write_bytes(b)
    (evidence/"manifest.json").write_text(json.dumps(dict(commit=run("git","-C",ROOT,"rev-parse","HEAD"),
        machine=os.uname().machine,kernel=os.uname().release,qualification=("reconciliation-second-snapshot-eio-only" if second_snapshot else "reconciliation-native-read-eio-only"),
        fixture_sha256={n:sha(b) for n,b in images.items()})),encoding="utf-8")
    try:
        with (evidence/"cases.jsonl").open("x",encoding="utf-8") as out:
            for n in ROLES:
                out.write(json.dumps(case(root,evidence,images,n,second_snapshot=second_snapshot))+"\n")
                out.flush()
    finally:
        with (evidence/"sha256.txt").open("x",encoding="utf-8") as out:
            for p in sorted(evidence.iterdir()):
                if p.is_file() and p.name!="sha256.txt":
                    out.write(f"{digest(p)}  {p.name}\n")


if __name__=="__main__":
    main()
