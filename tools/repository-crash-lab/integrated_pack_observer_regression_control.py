"""Hosted-only negative controls, never a normal observer entrypoint."""
import fcntl
import os
from pathlib import Path
import sys
import integrated_pack_observer as observer
from integrated_crash_oracle import require
from private_anchor_io import owned,READ_FLAGS


def main():
    require(os.environ.get("GITHUB_ACTIONS")=="true" and
            os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and os.getuid()!=0,
            "hosted only")
    control=sys.argv.pop(1)
    target=Path(sys.argv[1])
    require(control in ("alias","reopen"),"unknown regression control")
    open_dir=observer.open_dir
    read_pack=observer.read_pack
    alias=None
    exercised=False

    def controlled_open(path,*,dir_fd=None):
        nonlocal alias
        fd=open_dir(path,dir_fd=dir_fd)
        if control=="alias" and dir_fd is None and Path(path)==target:
            require(alias is None,"duplicate regression lease")
            try:
                alias=fcntl.fcntl(fd,fcntl.F_DUPFD_CLOEXEC,900)
            except BaseException:
                os.close(fd)
                raise
        return fd

    def controlled_read(lease,path,evidence,label,owner):
        nonlocal alias,exercised
        if not exercised and control=="alias":
            require(alias is not None,"missing alias")
            with owned(alias) as other:
                alias=None
                fcntl.flock(other,fcntl.LOCK_UN)
                # Replay the precise legacy counterexample, after the
                # independent blocked contender has already exited. This
                # negative-only subprocess is bounded by the runner timeout.
                fcntl.flock(other,fcntl.LOCK_EX)
            exercised=True
        row=read_pack(lease,path,evidence,label,owner)
        if not exercised and control=="reopen":
            with owned(os.open(path/"pack.lab",READ_FLAGS)):
                pass
            exercised=True
        return row

    observer.open_dir=controlled_open
    observer.read_pack=controlled_read
    try:
        observer.main()
        require(exercised,"regression control not executed")
    finally:
        if alias is not None:
            os.close(alias)


if __name__=="__main__":
    main()
