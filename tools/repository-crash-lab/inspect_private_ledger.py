"""New-process diagnostic only. Never open a ledger for write or resume."""
import json
import os
from pathlib import Path
import sys
from ledger_process_termination_oracle import observe, diagnostic


def main():
    if len(sys.argv)!=3:
        raise ValueError("expected private image path and external evidence path")
    path,out=map(Path,sys.argv[1:])
    data=observe(path)
    if data is not None:
        with out.open("xb") as stream:
            stream.write(data)
    print(json.dumps(dict(pid=os.getpid(),**diagnostic(data))))


if __name__=="__main__":
    main()
