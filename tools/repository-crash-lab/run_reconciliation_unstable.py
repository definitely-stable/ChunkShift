"""Hosted-only controlled out-of-contract mutation, never a production writer."""
import json
import os
from pathlib import Path
import sys

from integrated_crash_oracle import require,sha
from private_anchor_io import inode,open_dir,owned
from lease_lifetime_cases import assert_no_children,contend
from run_anchor_lease_lifetime import run_matrix
from run_reconciliation_negative import capture,rehash_anchor
from run_reconciliation_read_eio import cold
from reconciliation_second_snapshot import parked
from reconciliation_read_eio_oracle import witness,check_emitted
from reconciliation_unstable_oracle import MODES,ROLES,transition,result
from run import LAB


def write_exact(path,data,exclusive=False):
    flags=os.O_WRONLY|os.O_CLOEXEC|os.O_NOFOLLOW
    flags|=os.O_CREAT|os.O_EXCL if exclusive else os.O_TRUNC
    with owned(os.open(path,flags,0o600)) as fd:
        require(os.write(fd,data)==len(data),"short mutation write")
        os.fsync(fd)


def sync_dir(path):
    with owned(open_dir(path)) as fd:
        os.fsync(fd)


def case(mode,point,device,source,data,anchors,evidence):
    path=point/mode
    path.mkdir(mode=0o700)
    first={"anchor.lab":anchors[1],"intent.lab":data[:192]}
    second=dict(first)
    if mode=="anchor-bytes":
        second["anchor.lab"]=rehash_anchor(anchors[1],88)
    elif mode=="joint-advance":
        second={"anchor.lab":anchors[2],"intent.lab":data}
    for n,v in first.items():
        write_exact(path/n,v,True)
    sync_dir(path)
    sync_dir(point)
    dev,ino=inode(path.stat())
    require(dev==device.stat().st_rdev,"wrong fixture device")
    before=capture(path,None,evidence,mode+"-before")
    changed=None
    def activate():
        nonlocal changed
        # Intentional lease bypass only in this test-owned namespace.
        if mode=="anchor-inode":
            replacement=point/(mode+"-replacement")
            write_exact(replacement,first["anchor.lab"],True)
            os.replace(replacement,path/"anchor.lab")
            sync_dir(point)
        elif mode!="control":
            for n in ROLES:
                if first[n]!=second[n]:
                    write_exact(path/n,second[n])
        if mode!="control":
            sync_dir(path)
        changed=capture(path,None,evidence,mode+"-changed")
        transition(mode,before,changed,first,second)
        return dict(mode=mode,authority="NONE",before=before,changed=changed)
    label=mode+"-observer"
    prefix=evidence/(label+"-trace")
    args=["strace","-ff","-ttt","-yy","-x","-s","4096","-qq",
          "-e","trace=openat,read,close,flock,write,fsync,fdatasync,renameat,renameat2,unlinkat",
          "-o",str(prefix),sys.executable,"-B",str(LAB/"reconciliation_observer_checkpoint.py"),
          str(path),str(evidence),label,str(dev),str(ino),"cd"*32,"ab"*32]
    check_emitted(evidence,label,True)
    code,out,err,marker,barrier=parked(args,path,evidence,label,first,activate,
                lambda p,_:cold(p,p.stat().st_size),transition_key="mutation")
    assert_no_children(evidence,mode+"-after-observer")
    (evidence/(label+".stdout")).write_text(out,encoding="utf-8")
    (evidence/(label+".stderr")).write_text(err,encoding="utf-8")
    traces={p.suffix[1:]:p.read_text(encoding="utf-8") for p in evidence.glob(label+"-trace.*")}
    unstable=mode!="control"
    syscalls=witness(traces,path,"anchor.lab",False,first,checkpoint_line=marker,
                     result_line=out,pipes=barrier["pipes"],
                     second_images=second if unstable else None,unstable=unstable)
    require(syscalls["pid"]==barrier["marker"]["pid"] and
            syscalls["lease_fd"]==barrier["marker"]["lease_fd"],"checkpoint identity differs")
    check_emitted(evidence,label,unstable)
    emitted=set() if unstable else {"anchor","ledger"}
    if not unstable:
        for role,n in zip(("anchor","ledger"),ROLES):
            require((evidence/(label+"-"+role+".bin")).read_bytes()==first[n],"control image differs")
    after=capture(path,None,evidence,mode+"-after")
    row=result(mode,code,out,err,emitted,changed,after)
    if row is not None:
        require(row["pid"]==syscalls["pid"] and row["lease_fd"]==syscalls["lease_fd"] and
                row["files"]==dict(anchor=barrier["marker"]["files"]["anchor.lab"],
                                  ledger=barrier["marker"]["files"]["intent.lab"],temp=None),
                "control identity differs")
    final=contend(path,evidence,mode+"-final","acquired")
    return dict(mode=mode,observer=row,returncode=code,syscalls=syscalls,barrier=barrier,
                emitted=sorted(emitted),unchanged_after_mutation=True,final_contention=final,
                authority="NONE",outcome="pass")


if __name__=="__main__":
    run_matrix(MODES,case,evidence_name="repository-reconciliation-unstable-evidence",
               qualification="reconciliation-unstable-observation-only")
