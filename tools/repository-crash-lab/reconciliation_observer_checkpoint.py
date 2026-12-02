"""Hosted-only checkpoint entrypoint; same accepted observer, no result at barrier."""
import json
import os
import sys

from integrated_crash_oracle import require, sha
from reconciliation_observer import main


def park(lease, first):
    names,temp,current,ledger,pending=first
    require(names==["anchor.lab","intent.lab"] and temp is None and pending==(None,None)
            and all(data is not None and ident is not None for data,ident in (current,ledger)),
            "unexpected checkpoint snapshot")
    marker=dict(kind="first-snapshot-complete",pid=os.getpid(),lease_fd=lease,
                names=names,files={n:dict(bytes=len(data),sha256=sha(data),inode=list(ident))
                for n,(data,ident) in zip(names,(current,ledger))},authority="NONE")
    print(json.dumps(marker),flush=True)
    require(sys.stdin.buffer.readline(64)==b"continue\n","invalid checkpoint release")


if __name__=="__main__":
    main(between_snapshots=park)
