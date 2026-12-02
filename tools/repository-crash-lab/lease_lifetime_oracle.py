"""Locked real-process lease matrix; diagnostic evidence, not recovery."""
from integrated_crash_oracle import require

MODES=("controller-first","worker-first","idle-eof")
EXPECTED={
    "controller-first":(["blocked","blocked","acquired"],-9,-9,192),
    "worker-first":(["blocked","blocked","acquired"],-9,-9,192),
    "idle-eof":(["blocked","acquired"],-9,0,0),
}


def verify(row):
    require(row["mode"] in MODES,"unknown mode")
    checks,controller,worker,size=EXPECTED[row["mode"]]
    require(row["controller_pid"]>0 and row["worker_pid"]>0 and
            row["controller_pid"]!=row["worker_pid"] and row["lease_fd"]>2,
            "process identity differs")
    require(row["contention"]==checks and row["controller_exit"]==controller and
            row["worker_exit"]==worker and row["ledger_bytes"]==size and
            row["anchor_count"]==0 and row["controller_fd"]==row["worker_fd"] and
            row["controller_fd"]==row["directory_inode"] and row["worker_cloexec"] is True and
            row["worker_exclusive_flock"] is True and row["controller_exclusive_flock"] is True and
            row["reallocation_rejected"] is True and row["authority"]=="NONE",
            "lease outcome differs")
    require(row["survivor"]==("worker" if row["mode"]=="controller-first" else
                              "controller" if row["mode"]=="worker-first" else None),
            "survivor identity differs")
    require(row["survivor_fd"]==(row["directory_inode"] if row["survivor"] else None) and
            row["survivor_exclusive_flock"] is bool(row["survivor"]),
            "surviving lease differs")
    require(row["outcome"]=="pass","case failed")
