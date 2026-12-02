"""Park actual anchor controller at an install boundary; hosted-only lab."""
import json
import os
from pathlib import Path
import signal
import sys

from integrated_crash_oracle import require
from private_anchor_io import Identity,LedgerWorker,Session,virgin_lease,inode
from anchor_install_cut_oracle import target,post_install,cut_boundary


def main():
    require(os.environ.get("GITHUB_ACTIONS")=="true" and
            os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and os.getuid()!=0,"hosted only")
    root,mode,source,device=sys.argv[1:]
    root,source=Path(root),Path(source)
    count=target(mode)
    data=source.read_bytes()
    require(len(data)==384,"fixture size")
    identity=Identity(bytes.fromhex("cd"*32),bytes.fromhex("ab"*32))
    with virgin_lease(root,mode,int(device)) as lease:
        worker=LedgerWorker(root/mode,source,data,lease)
        post=post_install(mode)
        witnesses={}
        def hook(stage,parent,n):
            if n!=count:
                return
            if post and stage=="before-install":
                # Witness temp identity BEFORE rename; no target filesystem
                # observation or write between rename and parent-flush cut.
                require(not witnesses,"duplicate pre-install witness")
                witnesses.update(temp_inode_before_install=list(inode(os.stat(
                    f"anchor-{n}.tmp",dir_fd=parent,follow_symlinks=False))),
                    prior_inode=list(session.current_inode) if session.current_inode is not None else None)
                return
            if stage!=cut_boundary(mode):
                return
            require(session.count==count-1 and len(session.history)==count and
                    len(worker.receipts)==count+1 and session.stopped,"live boundary differs")
            require(bool(witnesses)==post,"missing pre-install witness")
            if stage=="before-ack":
                require(parent is None and session.stage=="RETURN_ACK","wrong ACK boundary")
                witnesses.update(operation_parent_closed=True,
                                 prior_history_count=len(session.history),target_model_ack=False)
            print(json.dumps(dict(mode=mode,controller_pid=os.getpid(),worker_pid=worker.child.pid,
                lease_fd=lease,cut=stage,target=n,stage=session.stage,completed=list(session.completed),
                prior_count=session.count,acknowledged=False,stopped=session.stopped,
                ledger_receipt=worker.receipts[-1],**witnesses)),flush=True)
            while True:
                signal.pause()
        session=Session(lease,root/mode,identity,worker,hook)
        try:
            if count:
                session.perform(0)
            session.perform(count)
            raise ValueError("expected install-boundary park")
        finally:
            worker.close()


if __name__=="__main__":
    main()
