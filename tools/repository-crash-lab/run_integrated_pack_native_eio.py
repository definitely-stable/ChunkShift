"""Hosted-only cold selective physical Pack read EIO on fresh ext4 images."""
import ctypes
import fcntl
import json
import mmap
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import uuid

from dm_error_preflight import owned_loop,owned_mapper,run,table
from ext4_read_eio_oracle import BLOCK,SIZE,FIEMAP,error_table
from run_ext4_read_eio import mount,unmount,switch
from integrated_crash_oracle import require,sha,fixture_witness
from private_anchor_io import Identity,inode,open_dir,owned,READ_FLAGS
from lease_lifetime_cases import assert_no_children,enable_subreaper,contend
from run_integrated_pack_negatives import traced
from pack_fd_lifecycle import prove,events
from pack_native_eio_oracle import TARGETS,extent,refusal,geometry_name,output_inventory,no_second_snapshot
from pack_negative_oracle import check_provenance
from pack_observation_oracle import verify as positive,verifier_receipt
from run_reconciliation_negative import metadata
from intent_framing import encode_history
from intent_model import Binding,Kind,Record
from anchor_framing import Record as AnchorRecord,encode as encode_anchor
from run import ROOT,LAB,digest,invoke

MODES=tuple(s+"-"+n for s in ("sha256","blake3") for n in TARGETS)


def geometry(parent,evidence,label,phase):
    result={}
    for n in ("anchor.lab","intent.lab","pack.lab"):
        with owned(os.open(parent/n,READ_FLAGS)) as fd:
            size=os.fstat(fd).st_size
            require(size==(160 if n=="anchor.lab" else 384 if n=="intent.lab" else 65850),"wrong fixture extent")
            result[n]=[]
            for offset in range(0,size,BLOCK):
                b=bytearray(88)
                struct.pack_into("<QQIIII",b,0,offset,BLOCK,0,0,1,0)
                fcntl.ioctl(fd,FIEMAP,b,True)
                result[n].append(extent(b,offset))
                with (evidence/geometry_name(label,phase,n,offset)).open("xb") as out:
                    out.write(b)
    flat=[v for blocks in result.values() for v in blocks]
    require(len(flat)==19 and len(set(flat))==19,"overlapping or incomplete physical blocks")
    return result


def check_blocks(backing,extents,images,evidence,label,phase):
    for n,positions in extents.items():
        data=images[n]
        for i,p in enumerate(positions):
            block=backing[p:p+BLOCK]
            want=data[i*BLOCK:(i+1)*BLOCK]
            require(len(block)==BLOCK and block[:len(want)]==want,"physical payload differs")
            path=evidence/f"{label}-{phase}-{n}-{i*BLOCK}.bin"
            if phase=="after":
                require(block==(evidence/f"{label}-before-{n}-{i*BLOCK}.bin").read_bytes(),
                        "physical block changed")
            path.write_bytes(block)


def cold(path,size):
    with owned(os.open(path,READ_FLAGS)) as fd:
        require(os.fstat(fd).st_size==size,"wrong cache extent")
        os.posix_fadvise(fd,0,0,os.POSIX_FADV_DONTNEED)
        page=os.sysconf("SC_PAGE_SIZE")
        require(page==BLOCK,"unsupported cache page geometry")
        vector=(ctypes.c_ubyte*((size+page-1)//page))()
        libc=ctypes.CDLL(None,use_errno=True)
        libc.mincore.argtypes=[ctypes.c_void_p,ctypes.c_size_t,ctypes.POINTER(ctypes.c_ubyte)]
        libc.mincore.restype=ctypes.c_int
        with mmap.mmap(fd,size,access=mmap.ACCESS_COPY) as mapping:
            address=ctypes.c_char.from_buffer(mapping)
            try:
                require(libc.mincore(ctypes.addressof(address),size,vector)==0,"mincore failed")
            finally:
                del address
        require(not any(x&1 for x in vector),"fixture page resident; no fallback")
        return dict(page_bytes=page,vector=list(vector),target_resident=False)


def observe(parent,evidence,label,boundary,fault,images,*,activate=None,second_snapshot=False):
    require(type(second_snapshot) is bool and (not second_snapshot or activate is not None),
            "invalid second snapshot mode")
    suite=label.split("-",1)[0]
    fixture=json.loads((evidence/(suite+"-fixture.stdout")).read_text())
    raw=images["pack.lab"]
    dev,ino=inode(parent.stat())
    before=dict(directory=metadata(parent),members={},peer=None)
    for n,data in images.items():
        row=metadata(parent/n)
        require(stat.S_ISREG(row["mode"]) and row["size"]==len(data) and row["nlink"]==1,
                "wrong physical fixture metadata")
        before["members"][n]=dict(row,sha256=sha(data))
    (evidence/(label+"-metadata-before.json")).write_text(json.dumps(before))
    mount_info=run("findmnt","--noheadings","--output","FSTYPE,OPTIONS","--target",parent)
    (evidence/(label+"-mount.txt")).write_text(mount_info+"\n")
    fs,opts=mount_info.split(None,1)
    require(fs=="ext4" and {"ro","noatime"}<=set(opts.split(",")),"unsafe mount")
    cache={n:cold(parent/n,len(data)) for n,data in images.items()}
    (evidence/(label+"-cache.json")).write_text(json.dumps(cache))
    command=[sys.executable,"-B",str(LAB/"integrated_pack_observer.py"),
             str(parent),str(evidence),label,str(dev),str(ino),"cd"*32,"ab"*32,"01"*32,
             fixture["pack_id"],sha(raw),str(len(raw)),str(before["members"]["pack.lab"]["inode"][1])]
    output_inventory(evidence,label,True)
    assert_no_children(evidence,label+"-before")
    checkpoint=None
    if activate is None:
        code,out,err,traces=traced(command,evidence,label)
    else:
        from pack_retained_checkpoint import observe_parked
        command[2]=str(LAB/("integrated_pack_observer_second_checkpoint.py" if second_snapshot else
                            "integrated_pack_observer_retained_checkpoint.py"))
        code,out,err,traces,checkpoint=observe_parked(command,parent,evidence,label,images,fixture,before,suite,
                                                     activate,cold,second_snapshot=second_snapshot)
    assert_no_children(evidence,label+"-after")
    after=dict(directory=metadata(parent),members={n:dict(metadata(parent/n),sha256=sha(data))
               for n,data in images.items()},peer=None)
    (evidence/(label+"-metadata-after.json")).write_text(json.dumps(after))
    require(before==after and set(p.name for p in parent.iterdir())==set(images),"changed fixture metadata")
    def load(n):return json.loads((evidence/n).read_text())
    emitted=output_inventory(evidence,label,fault)
    phases=("first",) if fault and not second_snapshot else ("first","second")
    markers=[]
    for phase in phases:
        p=label+"-"+phase
        marker=load(p+"-ready.json");markers.append(marker)
        def fields(suffix):
            return {k:v.strip() for k,v in (l.split(":",1) for l in
                    (evidence/(p+suffix)).read_text().splitlines() if ":" in l)}
        check_provenance(load(p+"-fd-inventory.json"),marker,before,parent,
                         fields("-retained-pack-fdinfo.txt"),fields("-pack-fdinfo.txt"),fields("-lease-fdinfo.txt"))
        require((evidence/(p+"-release.txt")).read_bytes()==b"verify\n" and
                load(p+"-held-contender.json")==dict(returncode=23,stdout="blocked\n",stderr=""),
                "wrong verifier release or contention")
    if fault:
        p=label+("-second" if second_snapshot else "-first")
        if second_snapshot:
            refusal(code,out,err,(evidence/(p+".stdout")).read_text(),
                    (evidence/(p+".stderr")).read_text(),emitted)
            first=label+"-first"
            require(load(first+".stdout")==checkpoint["marker"]["verifier"] and
                    (evidence/(first+".stderr")).read_bytes()==b"","lost first verified snapshot receipt")
            require(markers[0]["pid"]!=markers[1]["pid"],"second verifier not fresh")
        elif checkpoint is None:
            refusal(code,out,err,(evidence/(p+".stdout")).read_text(),
                    (evidence/(p+".stderr")).read_text(),emitted)
        else:
            from pack_retained_eio_oracle import check_refusal
            check_refusal(code,out,err,emitted)
            require(load(p+".stdout")==checkpoint["marker"]["verifier"] and
                    (evidence/(p+".stderr")).read_bytes()==b"","late refusal lost verifier receipt")
        if not second_snapshot:
            no_second_snapshot(evidence,label)
        root=[(k,events(v)) for k,v in traces.items() if v and
              '"'+command[2]+'"' in v.splitlines()[0] and "execve(" in v.splitlines()[0]]
        require(len(root)==1,"wrong trace root")
        pid,seq=root[0]
        locks=[m for _,c in seq if (m:=re.fullmatch(r"flock\((\d+)<"+re.escape(str(parent))+r">, LOCK_EX\|LOCK_NB\)\s+= 0",c))]
        require(len(locks)==1,"wrong lease acquire")
        proof=prove(traces,int(pid),int(locks[0][1]),parent,command[2],markers,
                    refusal=boundary if checkpoint is None else None,checkpoint=checkpoint,
                    retained_fault=boundary if checkpoint is not None and not second_snapshot else None,
                    second_snapshot=second_snapshot,second_fault=boundary if second_snapshot else None)
        row=None
    else:
        require(code==0 and err=="","positive native control failed")
        row=json.loads(out)
        require(positive(suite+"-prepared-present",row,before,after,fixture,raw)=="PREPARED_PACK_EXACT_REVIEW",
                "wrong native control verdict")
        proof=prove(traces,row["pid"],row["lease_fd"],parent,command[2],row["verifiers"],
                    checkpoint=checkpoint,second_snapshot=second_snapshot)
        require(load("snapshot-"+label+".json")==row["snapshots"],"wrong control manifest")
        for p,m,v in zip(phases,markers,row["verifiers"]):
            prefix=label+"-"+p
            require(load(prefix+".stdout")==v and (evidence/(prefix+".stderr")).read_bytes()==b"",
                    "wrong full verifier receipt")
            verifier_receipt(m,v,v["pid"],v["fd"],before["members"]["pack.lab"]["inode"],v["mount"],raw,suite,fixture)
            for n,data in images.items():
                require((evidence/(label+"-"+n+".bin")).read_bytes()==data==
                        (evidence/(f"snapshot-{label}-{p}-{n}.bin")).read_bytes(),"wrong control bytes")
    (evidence/(label+"-fd-lifecycle.json")).write_text(json.dumps(proof))
    require(load(label+"-held-contender.json")==dict(returncode=23,stdout="blocked\n",stderr=""),
            "missing initial contender")
    final=contend(parent,evidence,label+"-final","acquired")
    result=dict(observer=row,fd_lifecycle=proof,cache=cache,returncode=code,
                final_contention=final,authority="NONE",errno=5 if fault else 0)
    if checkpoint is not None:
        result["checkpoint"]=checkpoint
    return result


def case(root,evidence,images,mode,*,retained=False,second_snapshot=False):
    require(type(retained) is bool and type(second_snapshot) is bool and not (retained and second_snapshot),
            "ambiguous fault activation boundary")
    late=retained or second_snapshot
    label=mode
    boundary=mode.split("-",1)[1]
    target=TARGETS[boundary]
    work=Path(tempfile.mkdtemp(prefix="chunkshift-observer-read-",dir=root))
    image,point=work/"backing.img",work/"mount"
    point.mkdir()
    token="CHUNKSHIFT-PACK-EIO-"+uuid.uuid4().hex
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
        extents=geometry(parent,evidence,label,"prepared")
        unmount_attempted=True
        unmount(point,device,False)
        mount_mode=None
        mount_attempted=unmount_attempted=False
        backing=image.read_bytes()
        baseline=sha(backing)
        require(len(backing)==SIZE,"backing extent")
        (evidence/(label+"-backing-before.img")).write_bytes(backing)
        check_blocks(backing,extents,images,evidence,label,"before")
        del backing
        assert_no_children(evidence,label+"-before-subreaper")
        enable_subreaper()
        subreaper=True
        assert_no_children(evidence,label+"-after-subreaper")
        mount_attempted=True
        mount(point,device,True)
        mount_mode=True
        require(geometry(parent,evidence,label,"control")==extents,"control extents differ")
        def control_activate():
            require(geometry(parent,evidence,label,"control-active")==extents,"control live extents differ")
            return table(name,linear)
        control=observe(parent,evidence,label+"-control",boundary,False,images,
                        activate=control_activate if late else None,second_snapshot=second_snapshot)
        unmount_attempted=True
        unmount(point,device,True)
        mount_mode=None
        mount_attempted=unmount_attempted=False
        controlled=image.read_bytes()
        control_digest=sha(controlled)
        require(len(controlled)==SIZE and control_digest==baseline,"control changed backing")
        (evidence/(label+"-backing-after-control.img")).write_bytes(controlled)
        del controlled
        fault=error_table(identity,extents["pack.lab"][target//BLOCK])
        (evidence/(label+"-planned-table.txt")).write_text(fault+"\n")
        if not late:
            transition=True
            active=switch(point,name,token,linear,fault)
            transition=False
            active_fault=True
            (evidence/(label+"-active-table.txt")).write_text(active+"\n")
        mount_attempted=True
        mount(point,device,True)
        mount_mode=True
        require(geometry(parent,evidence,label,"fault")==extents,"fault extents differ")
        def late_activate():
            nonlocal transition,active_fault,active
            from reconciliation_second_snapshot import switch_live_readonly
            transition=True
            active=switch_live_readonly(point,device,name,token,linear,fault)
            transition=False
            active_fault=True
            (evidence/(label+"-active-table.txt")).write_text(active+"\n")
            require(geometry(parent,evidence,label,"active")==extents,"live fault extents differ")
            return active
        failure=observe(parent,evidence,label+"-fault",boundary,True,images,
                        activate=late_activate if late else None,second_snapshot=second_snapshot)
        require(active_fault,"fault was not activated")
        unmount_attempted=True
        unmount(point,device,True)
        mount_mode=None
        mount_attempted=unmount_attempted=False
        after=image.read_bytes()
        fault_digest=sha(after)
        require(len(after)==SIZE and fault_digest==baseline,"fault changed backing")
        (evidence/(label+"-backing-after-fault.img")).write_bytes(after)
        check_blocks(after,extents,images,evidence,label,"after")
        del after
        transition=True
        restored=switch(point,name,token,fault,linear)
        transition=active_fault=False
        restored_digest=digest(image)
        require(restored_digest==baseline,"restore changed backing")
        # No remount of this failed observation image after restoring mapping.
        row=dict(mode=mode,target_logical=target,target_physical=extents["pack.lab"][target//BLOCK],extents=extents,block=BLOCK,backing_sha256=baseline,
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



def main(*,retained=False,second_snapshot=False):
    require(type(retained) is bool and type(second_snapshot) is bool and not (retained and second_snapshot),
            "ambiguous fault activation boundary")
    require(os.environ.get("GITHUB_ACTIONS")=="true" and
            os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and os.getuid()!=0,"hosted only")
    root=Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    require(ROOT!=root and ROOT not in root.parents and not run("git","-C",ROOT,"status","--porcelain"),
            "unsafe checkout")
    require(shutil.which("strace") is not None,"missing strace")
    qualifier=("second-eio" if second_snapshot else "retained-eio" if retained else "native-eio")
    evidence=root/f"repository-integrated-pack-{qualifier}-evidence"
    evidence.mkdir()
    (evidence/"manifest.json").write_text(json.dumps(dict(commit=run("git","-C",ROOT,"rev-parse","HEAD"),
        machine=os.uname().machine,kernel=os.uname().release,qualification=f"integrated-pack-{qualifier}-only")))
    try:
        with (evidence/"build.log").open("x") as log:
            subprocess.run(["dotnet","build",str(LAB/"ChunkShift.Repository.CrashLab.csproj"),"-c","Release",
                            "--disable-build-servers"],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,check=True)
        identity=Identity(bytes.fromhex("cd"*32),bytes.fromhex("ab"*32))
        with (evidence/"cases.jsonl").open("x") as out:
            for suite in ("sha256","blake3"):
                source=evidence/(suite+"-source.pack")
                fixture=invoke(["integrated-fixture",suite,source],evidence,suite+"-fixture")
                raw=source.read_bytes()
                fixture_witness(raw,fixture,suite)
                binding=Binding("01"*32,fixture["pack_id"],sha(raw),len(raw))
                ledger,anchor=encode_history(identity.ledger,(Record(Kind.INTENT,binding),Record(Kind.PREPARED,binding)))
                images={"anchor.lab":encode_anchor(AnchorRecord(identity,anchor)),"intent.lab":ledger,"pack.lab":raw}
                for n,data in images.items():
                    (evidence/(suite+"-fixture-"+n+".bin")).write_bytes(data)
                for boundary in TARGETS:
                    row=case(root,evidence,images,suite+"-"+boundary,retained=retained,second_snapshot=second_snapshot)
                    require(source.read_bytes()==raw,"pinned source changed")
                    out.write(json.dumps(row)+"\n");out.flush()
    finally:
        with (evidence/"sha256.txt").open("x") as out:
            for p in sorted(evidence.iterdir()):
                if p.is_file() and p.name!="sha256.txt":
                    out.write(f"{digest(p)}  {p.name}\n")


if __name__=="__main__":
    main()
