"""Strict controller-PID syscall witness for anchor journal EIO boundaries."""
import re
from integrated_crash_oracle import require,sha

BEFORE=["OPEN_PARENT","CHECK_CURRENT"]
FAILED=BEFORE+["CREATE_TEMP","WRITE_TEMP"]
COMPLETE=FAILED+["FLUSH_TEMP","CLOSE_TEMP","VERIFY_TEMP","RECHECK_CURRENT",
                 "REPLACE_CURRENT","FLUSH_PARENT","VERIFY_CURRENT","VERIFY_LEDGER","CLOSE_PARENT","RETURN_ACK"]


def marker_check(m,mode,fixture,*,parent_barrier=False):
    require(mode in ("control","fault") and type(parent_barrier) is bool,"unknown boundary")
    require(m["mode"]==mode and m["kind"]==("anchor-parent-checkpoint" if parent_barrier else "anchor-temp-checkpoint") and
            m["stage"]==("REPLACE_CURRENT" if parent_barrier else "CREATE_TEMP") and
            m["completed"]==(COMPLETE[:8] if parent_barrier else BEFORE) and m["prior_count"]==0 and
            m["stopped"] is True and type(m["pid"]) is int and m["pid"]>0 and
            type(m["worker_pid"]) is int and m["worker_pid"]>0 and m["worker_pid"]!=m["pid"] and
            type(m["lease_fd"]) is int and m["lease_fd"]>2 and
            type(m["parent_fd"]) is int and m["parent_fd"]>2 and m["parent_fd"]!=m["lease_fd"],
            "wrong checkpoint")
    require(m["receipt"]==dict(command="append-1",pid=m["worker_pid"],count=1,state="Observed",
              observed_bytes=192,owned=True,writer_closed=True,reader_closed=True,parent_closed=True,
              sha256=sha(fixture[:192])),"live ledger receipt differs")


def result_check(r,mode,fixture,*,parent_barrier=False):
    require(mode in ("control","fault") and type(parent_barrier) is bool,"unknown boundary")
    fault=mode=="fault"
    failed_stage="FLUSH_PARENT" if parent_barrier else "FLUSH_TEMP"
    failed_steps=COMPLETE[:9] if parent_barrier else FAILED
    require(r==dict(kind="anchor-parent-result" if parent_barrier else "anchor-temp-result",
                    mode=mode,stage=failed_stage if fault else "RETURN_ACK",
                    completed=failed_steps if fault else COMPLETE,count=0 if fault else 1,
                    stopped=fault,history_count=1 if fault else 2,ledger_receipts=2,
                    ledger_sha256=sha(fixture[:192]),errno=5 if fault else 0,
                    reuse_rejected=fault,acknowledged=not fault,worker_closed=True,authority="NONE"),
            "unexpected native result")


def trace_check(trace,path,parent_fd,lease_fd,fault,*,parent_barrier=False):
    """Match the complete target operation, after its exclusive temp create.

    The earlier genesis is not the fault target. Track opened descriptors,
    ordered reads, successful closes and all relevant target syscalls.
    """
    require(type(fault) is bool and type(parent_barrier) is bool,"unknown trace boundary")
    temp_fault=fault and not parent_barrier
    parent_fault=fault and parent_barrier
    parent=str(path)
    temp=parent+"/anchor-1.tmp"
    current=parent+"/anchor.lab"
    ledger=parent+"/intent.lab"
    targets={temp,current,ledger,parent}
    parent_tag=f"{parent_fd}<{parent}>"
    lease_tag=f"{lease_fd}<{parent}>"
    events=[]
    phase="seek"
    writer=None
    reader=None
    for raw in trace.splitlines():
        m=re.fullmatch(r"(?:\d+\.\d+ )?([a-zA-Z0-9_]+)\((.*)\)\s+= (.*)",raw.strip())
        if not m:
            require(not (phase!="seek" and any(f"<{p}>" in raw for p in targets)),
                    "unparsed target syscall")
            continue
        call,args,result=m.groups()
        first=args.split(",",1)[0]
        if phase=="seek":
            if call!="openat" or '"anchor-1.tmp"' not in args:
                continue
            opened=re.fullmatch(r'([^,]+), "anchor-1\.tmp", ([A-Z0-9_|]+), 0600',args)
            fd=re.fullmatch(r"(\d+)<"+re.escape(temp)+r">",result)
            require(opened is not None and opened[1]==parent_tag and fd is not None,
                    "wrong exclusive temp create")
            flags=set(opened[2].split("|"))
            require({"O_CREAT","O_EXCL","O_WRONLY","O_NOFOLLOW","O_CLOEXEC"}<=flags and
                    not flags&{"O_RDWR","O_TRUNC"} and int(fd[1]) not in (parent_fd,lease_fd),
                    "wrong exclusive create flags or descriptor")
            writer=f"{fd[1]}<{temp}>"
            phase="write"
            events.append("create")
            continue

        relevant=any(f"<{p}>" in args or f"<{p}>" in result for p in targets)
        if not relevant:
            continue
        if phase=="write":
            require(call=="write" and first==writer and args.endswith(", 160") and result=="160",
                    "wrong writer write")
            events.append("write")
            phase="sync"
        elif phase=="sync":
            require(call=="fsync" and args==writer and
                    result==("-1 EIO (Input/output error)" if temp_fault else "0"),"wrong fsync result")
            events.append("fsync")
            phase="writer-close"
        elif phase=="writer-close":
            require(call=="close" and args==writer and result=="0","writer close failed")
            events.append("close")
            phase="parent-close" if temp_fault else "temp-open"
        elif phase in ("temp-open","recheck-open","current-open","ledger-open","temp-missing"):
            name={"temp-open":"anchor-1.tmp","recheck-open":"anchor.lab",
                  "current-open":"anchor.lab","ledger-open":"intent.lab","temp-missing":"anchor-1.tmp"}[phase]
            opened=re.fullmatch(r'([^,]+), "([^"]+)", ([A-Z0-9_|]+)',args)
            require(call=="openat" and opened is not None and opened[1]==parent_tag and
                    opened[2]==name,"wrong readback open")
            flags=set(opened[3].split("|"))
            require({"O_RDONLY","O_NOFOLLOW","O_CLOEXEC"}<=flags and
                    not flags&{"O_CREAT","O_WRONLY","O_RDWR","O_TRUNC"},"unsafe readback flags")
            if phase=="temp-missing":
                require(result=="-1 ENOENT (No such file or directory)","temporary name survived")
                events.append("temp-missing")
                phase="ledger-open"
            else:
                fd=re.fullmatch(r"(\d+)<"+re.escape(parent+"/"+name)+r">",result)
                require(fd is not None and int(fd[1]) not in (parent_fd,lease_fd),"wrong reader descriptor")
                reader=f"{fd[1]}<{parent}/{name}>"
                phase=phase.replace("-open","-read")
        elif phase.endswith("-read"):
            want="192" if phase=="ledger-read" else "160"
            require(call=="read" and first==reader and result==want,"wrong readback bytes")
            phase=phase.replace("-read","-eof")
        elif phase.endswith("-eof"):
            require(call=="read" and first==reader and result=="0","wrong readback EOF")
            phase=phase.replace("-eof","-close")
        elif phase in ("temp-close","recheck-close","current-close","ledger-close"):
            require(call=="close" and args==reader and result=="0","reader close failed")
            events.append(phase)
            reader=None
            phase={"temp-close":"recheck-open","recheck-close":"install",
                   "current-close":"temp-missing","ledger-close":"parent-close"}[phase]
        elif phase=="install":
            require(call=="renameat" and
                    args==f'{parent_tag}, "anchor-1.tmp", {parent_tag}, "anchor.lab"' and
                    result=="0","wrong native install")
            events.append("install")
            phase="parent-sync"
        elif phase=="parent-sync":
            require(call=="fsync" and args==parent_tag and
                    result==("-1 EIO (Input/output error)" if parent_fault else "0"),"wrong parent barrier")
            events.append("parent-sync")
            phase="parent-close" if parent_fault else "current-open"
        elif phase=="parent-close":
            require(call=="close" and args==parent_tag and result=="0","operation close differs")
            events.append("parent-close")
            phase="lease-close"
        elif phase=="lease-close":
            require(call=="close" and args==lease_tag and result=="0","lease close differs")
            events.append("lease-close")
            phase="done"
        else:
            raise ValueError("unexpected target syscall after lease close")
    expected=["create","write","fsync","close"]
    if not temp_fault:
        expected+=["temp-close","recheck-close","install","parent-sync"]
        if not parent_fault:
            expected+=["current-close","temp-missing","ledger-close"]
    expected+=["parent-close","lease-close"]
    require(phase=="done" and events==expected,"incomplete ordered native lifecycle")
    receipt=dict(write=160,fsync_errno=5 if temp_fault else 0,writer_closed=True,
                 operation_parent_closed=True,lease_closed=True,installed=not temp_fault,
                 parent_sync=0 if fault else 1,events=events)
    if parent_barrier:
        receipt["parent_fsync_errno"]=5 if parent_fault else 0
    return receipt
