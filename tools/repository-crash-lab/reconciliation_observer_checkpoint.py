"""Hosted-only checkpoint entrypoint; same accepted observer, no result at barrier."""
import json
import os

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
    # Atomic bounded pipe message, no buffered stdout or stdin read-ahead.
    payload=(json.dumps(marker)+"\n").encode("utf-8")
    require(len(payload)<=4096 and os.write(1,payload)==len(payload),"short checkpoint write")
    require(os.read(0,64)==b"continue\n","invalid checkpoint release")


if __name__=="__main__":
    main(between_snapshots=park)
