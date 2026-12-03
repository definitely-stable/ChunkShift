"""Second-snapshot native EIO contract for the fixed P0 fixture."""
from integrated_crash_oracle import require,sha
from pack_retained_eio_oracle import checkpoint_pipe_io


def check_marker(marker,pid,lease,receipt,images,before):
    expected=dict(kind="first-pack-snapshot-complete",pid=pid,lease_fd=lease,
        names=sorted(images),files={n:dict(bytes=len(data),sha256=sha(data),
            inode=before["members"][n]["inode"]) for n,data in images.items()},
        verifier=receipt,authority="NONE")
    require(marker==expected,"first complete Pack snapshot marker differs")


def snapshot_checkpoint_io(root,checkpoint,*,pid,lease,fd,verifier_pid,first_close,next_listing,lease_close,fault):
    marker=checkpoint["marker"]
    require(marker["kind"]=="first-pack-snapshot-complete" and
            marker["pid"]==pid and marker["lease_fd"]==lease and
            marker["verifier"]["pid"]==verifier_pid and marker["verifier"]["fd"]==fd and
            marker["authority"]=="NONE","second snapshot checkpoint identity differs")
    t,u=checkpoint_pipe_io(root,checkpoint,lease_close=lease_close,fault=fault)
    require(first_close<t<u<next_listing<lease_close,
            "checkpoint not after first retained close and before second listing")
    return t
