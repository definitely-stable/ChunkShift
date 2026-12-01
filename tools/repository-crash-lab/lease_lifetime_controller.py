"""Real controller for destructive lease-lifetime qualification; hosted only."""
import json
import os
from pathlib import Path
import signal
import sys
from integrated_crash_oracle import require
from private_anchor_io import Identity,LedgerWorker,Session,virgin_lease
from lease_lifetime_oracle import MODES


def main():
    require(os.environ.get("GITHUB_ACTIONS")=="true" and
            os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and os.getuid()!=0,"hosted only")
    root,mode,source,device=sys.argv[1:]
    require(mode in MODES,"unknown mode")
    root,source=Path(root),Path(source)
    fixture=source.read_bytes()
    require(len(fixture)==384,"fixture size")
    identity=Identity(bytes.fromhex("cd"*32),bytes.fromhex("ab"*32))
    with virgin_lease(root,mode,int(device)) as lease:
        def park(marker):
            print(json.dumps(dict(mode=mode,controller_pid=os.getpid(),worker_pid=worker.child.pid,
                                  lease_fd=lease,marker=marker)),flush=True)
            while True:
                signal.pause()
        worker=LedgerWorker(root/mode,source,fixture,lease,
                            park_callback=park if mode!="idle-eof" else None)
        try:
            session=Session(lease,root/mode,identity,worker)
            session.perform(0)
            if mode=="idle-eof":
                park(dict(kind="idle-after-genesis",receipt=worker.receipts[-1]))
            else:
                session.perform(1)
                raise ValueError("expected parked append")
        finally:
            worker.close()


if __name__=="__main__":
    main()
