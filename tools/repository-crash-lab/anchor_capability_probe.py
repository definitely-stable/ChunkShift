"""Hosted anchor capability scenario worker; invoked under strace."""
import errno
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys

from private_anchor_io import (Identity, LedgerWorker, Session, virgin_lease, owned,
                               open_dir, read_at, CURRENT, CREATE_FLAGS, RECORD_BYTES, decode)
from integrated_crash_oracle import require, sha

MODES=("success","missing","temp-collision","replaced","bootstrap-collision")


def contender(path,blocked):
    r=subprocess.run([sys.executable,"-B",__file__,"contend",str(path)],
                     capture_output=True,text=True,timeout=30)
    require(r.returncode==(23 if blocked else 0) and r.stdout==("blocked\n" if blocked else "acquired\n"),
            "independent lock contender differs")


def create_at(parent,name,data):
    with owned(os.open(name,CREATE_FLAGS,0o600,dir_fd=parent)) as fd:
        require(os.write(fd,data)==len(data),"short fault fixture write")


def main():
    if len(sys.argv)==3 and sys.argv[1]=="contend":
        with owned(open_dir(sys.argv[2])) as fd:
            try:
                fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:
                print("blocked")
                return 23
            print("acquired")
        return 0
    require(len(sys.argv)==6,"expected root, case, source, evidence, device")
    root,mode,source,evidence,device=sys.argv[1:]
    require(mode in MODES,"unknown mode")
    require(os.environ.get("GITHUB_ACTIONS")=="true" and
            os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and os.getuid()!=0,
            "hosted only")
    root,source,evidence=map(Path,(root,source,evidence))
    path=root/mode
    fixture=source.read_bytes()
    require(len(fixture)==384,"fixture size")
    identity=Identity(bytes.fromhex("cd"*32),bytes.fromhex("ab"*32))
    sentinel=b"collision"
    failure=None
    with virgin_lease(root,mode,int(device)) as lease:
        contender(path,True)
        worker=LedgerWorker(path,source,fixture,lease)

        def hook(stage,parent,count):
            if mode=="bootstrap-collision" and count==0 and stage=="before-install":
                create_at(parent,CURRENT,sentinel)
            if mode=="replaced" and count==1 and stage=="before-recheck":
                old,_=read_at(parent,CURRENT,RECORD_BYTES)
                os.rename(CURRENT,"saved.lab",src_dir_fd=parent,dst_dir_fd=parent)
                create_at(parent,CURRENT,old)

        session=Session(lease,path,identity,worker,hook)
        try:
            try:
                for count in range(3):
                    if count==1 and mode=="missing":
                        os.rename(CURRENT,"saved.lab",src_dir_fd=lease,dst_dir_fd=lease)
                    if count==1 and mode=="temp-collision":
                        create_at(lease,"anchor-1.tmp",sentinel)
                    result=session.perform(count)
                    actual,_=read_at(lease,CURRENT,RECORD_BYTES)
                    require(actual==result and decode(actual,identity).anchor.count==count,
                            "anchor evidence differs")
                    (evidence/f"{mode}-anchor-{count}.bin").write_bytes(actual)
            except (ValueError,OSError) as exc:
                if mode=="success":
                    raise
                failure=dict(stage=session.stage,type=type(exc).__name__,errno=getattr(exc,"errno",None),
                             completed=list(session.completed))
            if mode=="success":
                require(failure is None and session.count==2 and not session.stopped,"success lifecycle")
            else:
                expected={"missing":("ADMISSION",None,0,1),
                          "temp-collision":("CREATE_TEMP",errno.EEXIST,0,2),
                          "replaced":("RECHECK_CURRENT",None,0,2),
                          "bootstrap-collision":("INSTALL_EXCLUSIVE",errno.EEXIST,-1,1)}[mode]
                require(failure is not None and
                        (failure["stage"],failure["errno"],session.count,len(worker.receipts))==expected and
                        session.stopped,"negative lifecycle differs")
                # No further physical work on the poisoned session.
                prior=len(worker.receipts)
                try:
                    session.perform(session.count+1)
                except ValueError:
                    pass
                else:
                    raise ValueError("poisoned session reused")
                require(len(worker.receipts)==prior,"poisoned session issued ledger command")
            row=dict(mode=mode,pid=os.getpid(),count=session.count,stopped=session.stopped,
                     failure=failure,history=session.history,receipts=worker.receipts,lock_blocked=True)
        finally:
            worker.close()
    contender(path,False)
    # A fresh allocation request against existing namespace must fail without
    # reopening a ledger or reconstructing a virgin permit.
    try:
        with virgin_lease(root,mode,int(device)):
            raise AssertionError("existing namespace admitted")
    except FileExistsError:
        pass
    row.update(lock_released=True,reallocation_rejected=True)
    print(json.dumps(row))
    return 0


if __name__=="__main__":
    sys.exit(main())
