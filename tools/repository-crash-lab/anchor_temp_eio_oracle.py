"""Strict controller-PID syscall witness for temporary anchor journal EIO."""
import re
from integrated_crash_oracle import require,sha

BEFORE=["OPEN_PARENT","CHECK_CURRENT"]
FAILED=BEFORE+["CREATE_TEMP","WRITE_TEMP"]
COMPLETE=FAILED+["FLUSH_TEMP","CLOSE_TEMP","VERIFY_TEMP","RECHECK_CURRENT",
                 "REPLACE_CURRENT","FLUSH_PARENT","VERIFY_CURRENT","VERIFY_LEDGER","CLOSE_PARENT","RETURN_ACK"]


def marker_check(m,mode,fixture):
    require(m["mode"]==mode and m["kind"]=="anchor-temp-checkpoint" and
            m["stage"]=="CREATE_TEMP" and m["completed"]==BEFORE and m["prior_count"]==0 and
            m["stopped"] is True and type(m["pid"]) is int and m["pid"]>0 and
            type(m["worker_pid"]) is int and m["worker_pid"]>0 and m["worker_pid"]!=m["pid"] and
            type(m["lease_fd"]) is int and m["lease_fd"]>2 and
            type(m["parent_fd"]) is int and m["parent_fd"]>2 and m["parent_fd"]!=m["lease_fd"],
            "wrong checkpoint")
    require(m["receipt"]==dict(command="append-1",pid=m["worker_pid"],count=1,state="Observed",
              observed_bytes=192,owned=True,writer_closed=True,reader_closed=True,parent_closed=True,
              sha256=sha(fixture[:192])),"live ledger receipt differs")


def result_check(r,mode,fixture):
    fault=mode=="fault"
    require(r==dict(kind="anchor-temp-result",mode=mode,stage="FLUSH_TEMP" if fault else "RETURN_ACK",
                    completed=FAILED if fault else COMPLETE,count=0 if fault else 1,
                    stopped=fault,history_count=1 if fault else 2,ledger_receipts=2,
                    ledger_sha256=sha(fixture[:192]),errno=5 if fault else 0,
                    reuse_rejected=fault,acknowledged=not fault,worker_closed=True,authority="NONE"),
            "unexpected native result")


def trace_check(trace,path,parent_fd,lease_fd,fault):
    parent=str(path); temp=parent+"/anchor-1.tmp"; current=parent+"/anchor.lab"
    calls=[]
    for raw in trace.splitlines():
        m=re.fullmatch(r"(?:\d+\.\d+ )?([a-zA-Z0-9_]+)\((.*)\)\s+= (.*)",raw.strip())
        if m:
            calls.append(m.groups())
        elif f"<{temp}>" in raw:
            raise ValueError("unparsed target syscall")
    events=[]; writer=None; writer_closed=False; installed=False; parent_sync=0
    operation_close=False; lease_close=False
    for call,args,result in calls:
        if call=="openat":
            m=re.fullmatch(r'([^,]+), "anchor-1\.tmp", ([A-Z0-9_|]+)(?:, 0[0-7]+)?',args)
            if m:
                require(m[1]==f"{parent_fd}<{parent}>","wrong temp parent")
                flags=set(m[2].split("|"))
                fd=re.fullmatch(r"(\d+)<"+re.escape(temp)+r">",result)
                if writer is None:
                    require(fd is not None and {"O_CREAT","O_EXCL","O_WRONLY","O_NOFOLLOW","O_CLOEXEC"}<=flags,
                            "wrong exclusive create")
                    writer=int(fd[1]);events.append("create")
                else:
                    require(not fault and writer_closed and not flags&{"O_CREAT","O_WRONLY","O_RDWR","O_TRUNC"},
                            "unexpected temp reopen")
            elif f"<{temp}>" in result:
                raise ValueError("unexpected temp open")
        if writer is None:
            continue
        first=args.split(",",1)[0]
        if first==f"{writer}<{temp}>" and not writer_closed:
            if call=="write":
                require(re.fullmatch(r'.*, 160',args) is not None and result=="160","wrong write")
                events.append("write")
            elif call=="fsync":
                require(result==("-1 EIO (Input/output error)" if fault else "0"),"wrong fsync result")
                events.append("fsync")
            elif call=="close":
                require(result=="0","writer close failed");events.append("close");writer_closed=True
            elif call in ("fdatasync","pwrite64"):
                raise ValueError("unexpected target I/O")
        elif call in ("write","fsync","fdatasync","pwrite64") and (f"<{temp}>" in args or f"<{current}>" in args):
            raise ValueError("unexpected target I/O after writer lifecycle")
        if call in ("renameat","renameat2","rename") and f"<{parent}>" in args:
            require(not fault and writer_closed and not installed and call=="renameat" and
                    args==f'{parent_fd}<{parent}>, "anchor-1.tmp", {parent_fd}<{parent}>, "anchor.lab"' and result=="0",
                    "unexpected install")
            installed=True
        if call in ("fsync","fdatasync") and first==f"{parent_fd}<{parent}>":
            require(not fault and installed and call=="fsync" and result=="0","unexpected parent barrier")
            parent_sync+=1
        if call=="close" and first==f"{parent_fd}<{parent}>":
            require(writer_closed and not operation_close and result=="0","operation close differs")
            operation_close=True
        if call=="close" and first==f"{lease_fd}<{parent}>":
            require(operation_close and not lease_close and result=="0","lease close differs")
            lease_close=True
    require(events==["create","write","fsync","close"] and
            operation_close and lease_close and installed==(not fault) and
            parent_sync==(0 if fault else 1),"writer or parent lifecycle differs")
    return dict(write=160,fsync_errno=5 if fault else 0,writer_closed=True,
                operation_parent_closed=True,lease_closed=True,installed=installed,parent_sync=parent_sync)
