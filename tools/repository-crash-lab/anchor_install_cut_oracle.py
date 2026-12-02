"""Locked pre-install crash matrix: observational, no recovery authority."""
from hashlib import sha256

MODES=("bootstrap-before-install","advance-before-install")
STEPS=["OPEN_PARENT","CHECK_CURRENT","CREATE_TEMP","WRITE_TEMP","FLUSH_TEMP",
       "CLOSE_TEMP","VERIFY_TEMP","RECHECK_CURRENT"]


def require(ok,message):
    if not ok:
        raise ValueError(message)


def target(mode):
    require(mode in MODES,"unknown mode")
    return MODES.index(mode)


def verify_marker(marker,mode,data):
    count=target(mode)
    require(marker["mode"]==mode and type(marker["controller_pid"]) is int and
            type(marker["worker_pid"]) is int and marker["controller_pid"]>0 and
            marker["worker_pid"]>0 and marker["controller_pid"]!=marker["worker_pid"] and
            type(marker["lease_fd"]) is int and marker["lease_fd"]>2,"marker identity")
    receipt=dict(command="create" if count==0 else "append-1",
                 pid=marker["worker_pid"],count=count,state="Observed",
                 observed_bytes=count*192,owned=True,writer_closed=True,
                 reader_closed=True,parent_closed=True,
                 sha256=sha256(data[:count*192]).hexdigest())
    require(marker["cut"]=="before-install" and marker["target"]==count and
            marker["stage"]==("INSTALL_EXCLUSIVE" if count==0 else "REPLACE_CURRENT") and
            marker["completed"]==STEPS and marker["prior_count"]==count-1 and
            marker["acknowledged"] is False and marker["stopped"] is True and
            marker["ledger_receipt"]==receipt,"pre-install boundary differs")


def verify(row):
    count=target(row["mode"])
    require(row["controller_exit"]==-9 and row["worker_exit"]==0 and
            row["contention"]==["blocked","acquired"],"process or lock outcome")
    require(row["controller_fd"]==row["worker_fd"]==row["directory_inode"] and
            row["worker_cloexec"] is True,"lease identity")
    require(row["anchor_count"]==(None if count==0 else 0) and
            row["temp_count"]==count and row["ledger_bytes"]==192*count and
            row["names"]==sorted(["intent.lab",f"anchor-{count}.tmp"]+
                                  (["anchor.lab"] if count else [])),"post-exit geometry")
    require(row["acknowledged"] is False and row["reallocation_rejected"] is True and
            row["authority"]=="NONE" and row["outcome"]=="pass","unsafe verdict")
