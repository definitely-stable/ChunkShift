"""Park actual anchor controller before install; hosted-only lab."""
import json
import os
from pathlib import Path
import signal
import sys

from integrated_crash_oracle import require
from private_anchor_io import Identity,LedgerWorker,Session,virgin_lease
from anchor_install_cut_oracle import target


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
        def hook(stage,parent,n):
            if stage!="before-install" or n!=count:
                return
            require(session.count==count-1 and len(session.history)==count and
                    len(worker.receipts)==count+1 and session.stopped,"live boundary differs")
            print(json.dumps(dict(mode=mode,controller_pid=os.getpid(),worker_pid=worker.child.pid,
                lease_fd=lease,cut=stage,target=n,stage=session.stage,completed=list(session.completed),
                prior_count=session.count,acknowledged=False,stopped=session.stopped,
                ledger_receipt=worker.receipts[-1])),flush=True)
            while True:
                signal.pause()
        session=Session(lease,root/mode,identity,worker,hook)
        try:
            if count:
                session.perform(0)
            session.perform(count)
            raise ValueError("expected pre-install park")
        finally:
            worker.close()


if __name__=="__main__":
    main()
