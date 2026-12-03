"""Independent syscall witness for one cooperative directory flock lifetime.

strace -ff -ttt -yy records every descendant, including threads sharing the
observer's fd table. No claim about adversarial actors outside this process tree.
"""
from decimal import Decimal
import re
from integrated_crash_oracle import require

SYSCALLS="execve,execveat,open,openat,openat2,read,readv,pread64,preadv,preadv2,lseek,write,close,close_range,dup,dup2,dup3,fcntl,flock,clone,clone3,fork,vfork,unshare,exit,exit_group,sendmsg,recvmsg,sendmmsg,recvmmsg,pidfd_getfd,io_uring_setup,io_uring_enter,io_uring_register,open_by_handle_at"
MEMBERS=("anchor.lab","intent.lab","pack.lab")
LINE=re.compile(r"^(\d+\.\d+)\s+(.*)$")
RET=re.compile(r"\s+=\s+(-?\d+)(?:\s|<|$)")
FD=re.compile(r"^(\d+)(?:<[^>]*>)?(?:,|\))")


def events(trace):
    result=[]
    for line in trace.splitlines():
        match=LINE.fullmatch(line)
        require(match is not None,"missing syscall timestamp")
        result.append((Decimal(match[1]),match[2]))
    require(bool(result),"empty syscall trace")
    require(all(a[0]<=b[0] for a,b in zip(result,result[1:])),"unordered syscall trace")
    return result


def shared_tables(parsed,pid):
    # Threads (and any other CLONE_FILES child) can close or unlock the same
    # description. A normal fork/vfork without CLONE_FILES has a separate table.
    owners={pid}
    todo=[pid]
    while todo:
        current=todo.pop()
        for _,call in parsed[current]:
            if call.startswith(("clone(","clone3(")):
                require("<unfinished ..." not in call,"incomplete clone trace")
                if "CLONE_FILES" in call:
                    ret=RET.search(call)
                    require(ret is not None,"unparsed shared-table clone")
                    child=str(int(ret[1]))
                    if int(child)>0:
                        require(child in parsed and child not in owners,
                                "missing or repeated shared-table trace: "+child)
                        owners.add(child)
                        todo.append(child)
    return owners


def witness(traces,row,path,script):
    """Refuse any extra flock, early close, alias, or fd-table replacement."""
    pid=str(row["pid"])
    lease=row["lease_fd"]
    require(type(lease) is int and lease>2 and pid in traces,"missing observer trace")
    # Some runtime threads may have no selected syscalls; their empty trace
    # cannot contain a lease operation. Keep them in the shared-table map.
    parsed={k:events(v) if v.strip() else [] for k,v in traces.items()}
    root=parsed[pid]
    require(bool(root) and root[0][1].startswith("execve(") and
            ('"'+str(script)+'"') in root[0][1] and root[0][1].endswith("= 0"),
            "observer exec identity differs")
    owners=shared_tables(parsed,pid)
    tag=f"{lease}<{path}>"
    acquire=f"flock({tag}, LOCK_EX|LOCK_NB)"
    release=f"close({tag})"
    def exact(call,prefix):
        return re.fullmatch(re.escape(prefix)+r"\s+= 0",call) is not None
    def fd_call(call,name):
        if not call.startswith(name+"("):
            return None
        match=FD.match(call[len(name)+1:])
        return int(match[1]) if match else None
    flock=[(k,t,c) for k in owners for t,c in parsed[k]
           if fd_call(c,"flock")==lease or (c.startswith("flock(") and f"<{path}>" in c)]
    require(len(flock)==1 and flock[0][0]==pid and exact(flock[0][2],acquire),
            "lease flock sequence differs")
    start=flock[0][1]
    closes=[(k,t,c) for k in owners for t,c in parsed[k]
            if t>=start and fd_call(c,"close")==lease]
    require(len(closes)==1 and closes[0][0]==pid and exact(closes[0][2],release),
            "lease close sequence differs")
    end=closes[0][1]
    require(start<end,"empty lease lifetime")
    # All selected operations of the shared table are checked, not just
    # matching pathname strings. An fd reused under another path is unsafe.
    for k in owners:
        for t,call in parsed[k]:
            if not start<=t<=end:
                continue
            require(not call.startswith(("close_range(","unshare(","execve(","execveat(","exit_group(")),
                    "lease table lifetime operation")
            if call.startswith(("dup(","dup2(","dup3(")):
                args=call.split("(",1)[1]
                nums=re.match(r"(\d+)(?:<[^>]*>)?(?:,\s*(\d+)(?:<[^>]*>)?)?",args)
                require(nums is not None and lease not in
                        [int(n) for n in nums.groups() if n is not None],"lease descriptor alias")
            if call.startswith("fcntl("):
                require(fd_call(call,"fcntl") is not None,"unparsed fcntl")
                if fd_call(call,"fcntl")==lease:
                    require(re.match(r"fcntl\([^,]+,\s*F_GET(?:FD|FL)\)",call) is not None,
                            "lease descriptor fcntl")
            if call.startswith(("flock(","close(","dup(","dup2(","dup3(","fcntl(")):
                require("<unfinished ..." not in call,"incomplete lease syscall trace")
    # The independent trace must actually cover both physical snapshots:
    # each member is opened relative to the same lease, even for ENOENT.
    relative=[]
    for t,call in root:
        if call.startswith(f"openat({tag},"):
            for name in MEMBERS:
                if f'"{name}"' in call:
                    require(start<t<end,"member open outside lease")
                    relative.append(name)
                    break
    require(relative==list(MEMBERS)*2,"physical snapshot open sequence differs")
    # All reads/opens/closes on actual members, including the inherited Pack
    # fd in each verifier, lie inside the witnessed lifetime.
    for k,entries in parsed.items():
        for t,call in entries:
            member=any(f"<{path}/{n}>" in call for n in MEMBERS)
            if member and call.startswith(("open(","openat(","openat2(","read(","readv(","pread64(","preadv(","preadv2(","lseek(","close(")):
                require(start<t<end,"member operation outside lease")
            if k not in owners and call.startswith("flock(") and f"<{path}>" in call:
                require("LOCK_EX|LOCK_NB" in call and
                        re.search(r"=\s+-1\s+(?:EAGAIN|EWOULDBLOCK)\b",call) is not None,
                        "unexpected descendant lease operation")
    for item in row["verifiers"]:
        vp=str(item["pid"])
        require(vp in parsed and any(start<t<end and c.startswith("execve(") and
                '"pack-observation-fd"' in c and c.endswith("= 0") for t,c in parsed[vp]),
                "missing verifier exec trace")
        verifier_tasks=shared_tables(parsed,vp)
        require(not (verifier_tasks & owners),"verifier shares observer fd table")
        verified_closes=[(k,t,c) for k in verifier_tasks for t,c in parsed[k]
                         if start<t<end and exact(c,f"close({item['fd']}<{path}/pack.lab>)")]
        require(len(verified_closes)==1,"missing or repeated verifier checked close trace")
    writes=[t for t,c in root if fd_call(c,"write")==1]
    require(bool(writes) and all(t>end for t in writes),"observer result before lease close")
    return dict(pid=row["pid"],lease_fd=lease,shared_table_tasks=sorted(int(k) for k in owners),
                member_opens=relative,acquisitions=1,closes=1,continuous=True)


def reject_unlock_control(traces,row,path,script):
    pid=str(row["pid"])
    tag=f"{row['lease_fd']}<{path}>"
    root=events(traces[pid])
    locks=[c for _,c in root if c.startswith(f"flock({tag},")]
    require(len(locks)==3 and all(re.fullmatch(re.escape(f"flock({tag}, {op})")+r"\s+= 0",c)
                for c,op in zip(locks,("LOCK_EX|LOCK_NB","LOCK_UN","LOCK_EX|LOCK_NB"))),
            "negative control did not actually unlock and relock")
    try:
        witness(traces,row,path,script)
    except ValueError as exc:
        require(str(exc)=="lease flock sequence differs","wrong negative control refusal")
        return dict(rejected=True,reason=str(exc),actual_unlock_relock=True)
    raise ValueError("unlock/relock escaped independent trace oracle")
