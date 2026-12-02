"""Real anchor advance under a journal-only fault; hosted-only."""
import errno
import json
import os
from pathlib import Path
import sys
from integrated_crash_oracle import require
from private_anchor_io import Identity,LedgerWorker,Session,virgin_lease


def main():
    require(os.environ.get("GITHUB_ACTIONS")=="true" and
            os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and os.getuid()!=0,"hosted only")
    args=sys.argv[1:]
    parent_barrier=len(args)==5 and args[-1]=="--parent-barrier"
    require(len(args)==4 or parent_barrier,"unknown boundary")
    root,mode,source,device=args[:4]
    checkpoint="before-install" if parent_barrier else "before-create-temp"
    failed_stage="FLUSH_PARENT" if parent_barrier else "FLUSH_TEMP"
    require(mode in ("control","fault"),"unknown mode")
    root,source=Path(root),Path(source)
    fixture=source.read_bytes()
    require(len(fixture)==384,"fixture size")
    identity=Identity(bytes.fromhex("cd"*32),bytes.fromhex("ab"*32))
    with virgin_lease(root,mode,int(device)) as lease:
        worker=LedgerWorker(root/mode,source,fixture,lease)
        def hook(stage,parent,n):
            if stage!=checkpoint or n!=1:
                return
            print(json.dumps(dict(kind="anchor-parent-checkpoint" if parent_barrier else "anchor-temp-checkpoint",mode=mode,pid=os.getpid(),
                worker_pid=worker.child.pid,lease_fd=lease,parent_fd=parent,stage=session.stage,
                completed=list(session.completed),prior_count=session.count,stopped=session.stopped,
                receipt=worker.receipts[-1])),flush=True)
            require(sys.stdin.readline()=="continue\n","missing supervisor release")
        session=Session(lease,root/mode,identity,worker,hook)
        code=0
        reuse=False
        try:
            session.perform(0)
            try:
                session.perform(1)
            except OSError as exc:
                require(mode=="fault" and exc.errno==errno.EIO and session.stage==failed_stage,
                        "unexpected native failure")
                code=exc.errno
                completed=list(session.completed)
                prior=len(worker.receipts)
                try:
                    session.perform(1)
                except ValueError:
                    reuse=True
                else:
                    raise ValueError("poisoned session reused")
                require(len(worker.receipts)==prior and session.completed==completed,"reuse changed state")
            require((code==errno.EIO)==(mode=="fault"),"missing expected native failure")
            row=dict(kind="anchor-parent-result" if parent_barrier else "anchor-temp-result",mode=mode,stage=session.stage,
                     completed=list(session.completed),count=session.count,stopped=session.stopped,
                     history_count=len(session.history),ledger_receipts=len(worker.receipts),
                     ledger_sha256=worker.receipts[-1]["sha256"],errno=code,reuse_rejected=reuse,
                     acknowledged=session.count==1,worker_closed=True,authority="NONE")
        finally:
            worker.close()
    print(json.dumps(row),flush=True)


if __name__=="__main__":
    main()
