"""Locked anchor install crash matrices: observational, no recovery authority."""
from hashlib import sha256

MODES=("bootstrap-before-install","advance-before-install")
POST_MODES=("bootstrap-before-parent-flush","advance-before-parent-flush")
ACK_MODES=("bootstrap-before-ack","advance-before-ack")
FLUSHED_STEPS=["FLUSH_PARENT","VERIFY_CURRENT","VERIFY_LEDGER","CLOSE_PARENT"]
STEPS=["OPEN_PARENT","CHECK_CURRENT","CREATE_TEMP","WRITE_TEMP","FLUSH_TEMP",
       "CLOSE_TEMP","VERIFY_TEMP","RECHECK_CURRENT"]


def require(ok,message):
    if not ok:
        raise ValueError(message)


def target(mode):
    require(mode in MODES+POST_MODES+ACK_MODES,"unknown mode")
    return (MODES+POST_MODES+ACK_MODES).index(mode)%2


def post_install(mode):
    target(mode)
    return mode in POST_MODES+ACK_MODES


def cut_boundary(mode):
    target(mode)
    if mode in ACK_MODES:
        return "before-ack"
    return "before-parent-flush" if mode in POST_MODES else "before-install"


def valid_inode(value):
    return type(value) is list and len(value)==2 and all(type(v) is int and v>0 for v in value)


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
    install_step="INSTALL_EXCLUSIVE" if count==0 else "REPLACE_CURRENT"
    post=post_install(mode)
    preack=mode in ACK_MODES
    expected_stage="RETURN_ACK" if preack else "FLUSH_PARENT" if post else install_step
    expected_steps=STEPS+([install_step] if post else [])+(FLUSHED_STEPS if preack else [])
    require(marker["cut"]==cut_boundary(mode) and
            marker["target"]==count and marker["stage"]==expected_stage and
            marker["completed"]==expected_steps and
            marker["prior_count"]==count-1 and marker["acknowledged"] is False and
            marker["stopped"] is True and marker["ledger_receipt"]==receipt,"install boundary differs")
    if preack:
        require(marker["operation_parent_closed"] is True and
                marker["prior_history_count"]==count and
                marker["target_model_ack"] is False,"pre-ACK witness differs")
    if post:
        temp=marker["temp_inode_before_install"]
        prior=marker["prior_inode"]
        require(valid_inode(temp) and ((valid_inode(prior) and prior[0]==temp[0] and prior!=temp)
                if count else prior is None),"pre-rename inode witness")


def verify(row):
    count=target(row["mode"])
    require(row["controller_exit"]==-9 and row["worker_exit"]==0 and
            row["contention"]==["blocked","acquired"],"process or lock outcome")
    require(row["controller_fd"]==row["worker_fd"]==row["directory_inode"] and
            row["worker_cloexec"] is True,"lease identity")
    if post_install(row["mode"]):
        installed=row["installed_inode"]
        temp=row["temp_inode_before_install"]
        prior=row["prior_inode"]
        require(row["anchor_count"]==count and row["temp_count"] is None and
                row["names"]==["anchor.lab","intent.lab"] and
                valid_inode(installed) and installed==temp and
                installed[0]==row["directory_inode"][0] and
                ((valid_inode(prior) and prior[0]==installed[0] and prior!=installed)
                 if count else prior is None),"post-install geometry or inode differs")
    else:
        require(row["anchor_count"]==(None if count==0 else 0) and
                row["temp_count"]==count and
                row["names"]==sorted(["intent.lab",f"anchor-{count}.tmp"]+
                                      (["anchor.lab"] if count else [])),"pre-install geometry")
    require(row["ledger_bytes"]==192*count,"ledger extent")
    require(row["acknowledged"] is False and row["reallocation_rejected"] is True and
            row["authority"]=="NONE" and row["outcome"]=="pass","unsafe verdict")
