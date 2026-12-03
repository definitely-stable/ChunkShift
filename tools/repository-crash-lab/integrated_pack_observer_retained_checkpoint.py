"""Hosted-only checkpoint wrapper; normal observer is unchanged."""
import json
import os
import sys
import integrated_pack_observer as observer
from integrated_crash_oracle import require


def main():
    require(os.environ.get("GITHUB_ACTIONS")=="true" and
            os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and os.getuid()!=0,"hosted only")
    original=observer.verify_fd
    seen=False

    def verify(fd,path,lease,evidence,label):
        nonlocal seen
        receipt=original(fd,path,lease,evidence,label)
        if not seen:
            require(label.endswith("-first"),"wrong checkpoint phase")
            seen=True
            marker=dict(kind="verified-before-retained-read",pid=os.getpid(),lease_fd=lease,
                        pack_fd=fd,verifier=receipt,authority="NONE")
            line=(json.dumps(marker,separators=(",",":"))+"\n").encode()
            require(len(line)<4096 and os.write(1,line)==len(line),"checkpoint write failed")
            require(os.read(0,64)==b"continue\n","wrong checkpoint release")
        return receipt

    observer.verify_fd=verify
    observer.main()
    require(seen,"checkpoint not reached")


if __name__=="__main__":
    main()
