"""Common bounded physical P0 trace contract, not a general Linux OFD emulator."""
import re
from integrated_crash_oracle import require
from pack_lease_trace_oracle import events,shared_tables
from pack_native_eio_oracle import TARGETS,native_plan
from pack_retained_eio_oracle import retained_plan,checkpoint_io
from pack_second_eio_oracle import snapshot_checkpoint_io,absent_checkpoint_io

FULL=((65810,40),(65746,64),(0,64),(65610,136),(64,65536),(65600,7),(65607,3))
FAILURE_COUNTS={"header":3,"payload":6,"logical-key":6,"directory":4,"footer":2,"trailer":1,"truncated":1}
OPEN=("open(","openat(","openat2(","open_by_handle_at(")
READ=("read(","readv(","pread64(","preadv(","preadv2(")
DUP=("dup(","dup2(","dup3(")


def exact(c,prefix):
    return re.fullmatch(re.escape(prefix)+r"\s+= 0",c) is not None


def number(c,name):
    m=re.match(re.escape(name)+r"\((\d+)(?:<[^>]*>)?(?:,|\))",c)
    return int(m[1]) if m else None


def result_fd(c,path):
    m=re.search(r"\s+= (\d+)<"+re.escape(str(path))+r">$",c)
    return int(m[1]) if m else None


def tasks(parsed,pid):
    parents={}
    for k,seq in parsed.items():
        for _,c in seq:
            if not c.startswith(("clone(","clone3(","fork(","vfork(")):
                continue
            require("<unfinished ..." not in c,"incomplete process creation")
            m=re.search(r"\s+= (-?\d+)(?:\s|$)",c)
            require(m is not None,"unparsed process creation")
            child=str(int(m[1]))
            if int(child)>0:
                require(child not in parents and child in parsed,"missing or duplicate descendant trace")
                parents[child]=k
    require(set(parents)==set(parsed)-{pid},"unaccounted descendant trace")
    for child in parents:
        seen=set()
        while child!=pid:
            require(child not in seen and child in parents,"unrooted descendant")
            seen.add(child);child=parents[child]
    return parents


def protect(c,fd,tag,*,allowed_fcntl=()):
    if c.startswith(DUP):
        m=re.match(r"\w+\((\d+)(?:<[^>]*>)?(?:,\s*(\d+)(?:<[^>]*>)?)?",c)
        require(m is not None and fd not in [int(x) for x in m.groups() if x is not None],
                "tracked descriptor alias or replacement")
    if number(c,"fcntl")==fd:
        require(any(c.startswith("fcntl("+tag+", "+op+")") or
                    c.startswith("fcntl("+tag+", "+op+",") for op in allowed_fcntl),
                "tracked descriptor fcntl")
    require(not c.startswith(("close_range(","unshare(","io_uring_setup(","io_uring_enter(",
                              "io_uring_register(","pidfd_getfd(")),"unsupported tracked fd-table operation")
    require(not (c.startswith(("sendmsg(","recvmsg(","sendmmsg(","recvmmsg(")) and "SCM_RIGHTS" in c),
            "unsupported descriptor transfer")
    if c.startswith(OPEN):
        require(re.search(r"\s+= "+str(fd)+r"(?:<|$)",c) is None,"tracked descriptor replaced by open")


def stat_call(c,tag):
    # CPython fstat is fstat or newfstatat(AT_EMPTY_PATH), depending on
    # libc/architecture. Only successful descriptor-relative calls count.
    return ((c.startswith(f"fstat({tag}, ") or
             (c.startswith(f'newfstatat({tag}, "", ') and "AT_EMPTY_PATH" in c)) and
            re.search(r"\s+= 0$",c) is not None)


def positioned(c,tag):
    m=re.fullmatch(r"pread64\("+re.escape(tag)+r", .*, (\d+), (\d+)\)\s+= (\d+)",c)
    require(m is not None and int(m[1])==int(m[3]) and int(m[3])>0,
            "non-exact verifier read result")
    return int(m[2]),int(m[3])


def sequential(c,tag):
    m=re.fullmatch(r"read\("+re.escape(tag)+r", .*, (\d+)\)\s+= (\d+)",c)
    require(m is not None and int(m[1])==65536,"non-exact retained read result")
    return int(m[2])


def prove(traces,pid,lease,path,script,verifiers,*,refusal=None,gap=False,admission=None,
          checkpoint=None,retained_fault=None,second_snapshot=False,second_fault=None,
          unstable=False,second_absent=False,first_absent=False,retained_changed=False):
    """Fixed fixture protocol: no tracked aliases or alternate Pack opens.

    Two snapshots for success, one for structural refusal. The explicit gap
    control must complete phase one before unlocking; never continuous.
    """
    require(admission is None or (refusal is None and not gap and not verifiers and
            admission in ("symlink","dangling-symlink","hardlink","fifo","directory","empty","oversized")),
            "invalid admission proof request")
    require(type(retained_changed) is bool and (not retained_changed or
            (checkpoint is not None and not second_snapshot and not unstable and
             not first_absent and not second_absent and retained_fault is None and
             second_fault is None and refusal is None and admission is None and not gap and
             len(verifiers)==1)),"invalid retained mutation proof request")
    require(type(unstable) is bool and type(second_absent) is bool and type(first_absent) is bool and
            (not unstable or (second_snapshot and second_fault is None)) and
            (not first_absent or (second_snapshot and second_fault is None and
                                  unstable==(not second_absent))) and
            (not second_absent or unstable or first_absent),"invalid instability proof request")
    require(type(second_snapshot) is bool and
            (second_fault is None or (second_snapshot and second_fault in TARGETS)) and
            (not second_snapshot or (checkpoint is not None and retained_fault is None and len(verifiers)==2-int(first_absent)-int(second_absent))) and
            ((checkpoint is None and retained_fault is None) or
             (checkpoint is not None and refusal is None and admission is None and not gap and
              (verifiers or first_absent) and (retained_fault is None or retained_fault in TARGETS))),
            "invalid checkpoint proof request")
    pid=str(pid);path=str(path)
    require(type(lease) is int and lease>2,"bad lease fd")
    parsed={str(k):events(v) if v.strip() else [] for k,v in traces.items()}
    require(pid in parsed,"missing root trace")
    root=parsed[pid]
    require(root and root[0][1].startswith("execve(") and
            '"'+str(script)+'"' in root[0][1] and root[0][1].endswith("= 0"),"wrong root exec")
    parents=tasks(parsed,pid);owners=shared_tables(parsed,pid)
    tag=f"{lease}<{path}>";packpath=path+"/pack.lab"
    all_events=[(k,t,c) for k,seq in parsed.items() for t,c in seq]
    lease_opens=[(t,c) for t,c in root if c.startswith("openat(AT_FDCWD") and
                 f', "{path}", ' in c and result_fd(c,path)==lease]
    require(len(lease_opens)==1 and all(flag in lease_opens[0][1] for flag in
            ("O_RDONLY","O_NOFOLLOW","O_CLOEXEC","O_DIRECTORY")),"wrong lease open")
    opened=lease_opens[0][0]
    locks=[(k,t,c) for k,t,c in all_events if k in owners and c.startswith("flock(") and
           (number(c,"flock")==lease or f"<{path}>" in c)]
    locks.sort(key=lambda e:e[1])
    ops=("LOCK_EX|LOCK_NB","LOCK_UN","LOCK_EX|LOCK_NB") if gap else ("LOCK_EX|LOCK_NB",)
    require(len(locks)==len(ops) and all(k==pid and exact(c,f"flock({tag}, {op})")
                for (k,t,c),op in zip(locks,ops)),"wrong lease lock transitions")
    start=locks[0][1]
    # The number can be recycled for unrelated files AFTER checked close
    # (notably CPython traceback imports on the structural refusal path).
    closes=[(k,t,c) for k,t,c in all_events if k in owners and t>=opened and exact(c,f"close({tag})")]
    require(len(closes)==1 and closes[0][0]==pid,"wrong lease close")
    end=closes[0][1]
    require(opened<start<end,"wrong lease lifetime")
    for k,t,c in all_events:
        if k in owners and opened<=t<=end:
            if t!=opened:
                protect(c,lease,tag,allowed_fcntl=("F_GETFD","F_GETFL"))
            if number(c,"close")==lease:
                require(k==pid and t==end and exact(c,f"close({tag})"),"lease fd prematurely closed")
            require(not c.startswith(("execve(","execveat(","exit_group(")),"lease table replaced")
        if k not in owners and f"<{path}>" in c and not c.startswith(OPEN):
            independent=[(u,x) for u,x in parsed[k] if u<t and x.startswith("openat(AT_FDCWD")
                         and f', "{path}", ' in x and result_fd(x,path) is not None]
            require(len(independent)==1 and start<independent[0][0]<t<end,
                    "unaccounted descendant directory fd")
            cfd=result_fd(independent[0][1],path);ctag=f"{cfd}<{path}>"
            require((c.startswith(f"flock({ctag}, LOCK_EX|LOCK_NB)") and
                     re.search(r"=\s+-1\s+(?:EAGAIN|EWOULDBLOCK)\b",c)) or
                    exact(c,f"close({ctag})") or
                    (admission is not None and stat_call(c,ctag)),
                    "unexpected descendant directory operation")
    # All independent child processes (verifiers and contenders) must have
    # exited before checked lease close, even if they never used an inherited
    # directory descriptor. Threads sharing a table end with their process.
    for child in parents:
        creator=parents[child]
        created=[c for _,c in parsed[creator] if c.startswith(("clone(","clone3(","fork(","vfork("))
                 and re.search(r"\s+= "+child+r"$",c)]
        require(len(created)==1,"wrong child creation receipt")
        if "CLONE_FILES" not in created[0]:
            exits=[t for t,c in parsed[child] if re.fullmatch(r"exit_group\((?:0|1|23)\)\s+= \?",c)]
            require(len(exits)==1 and exits[0]<end,"descendant outlived lease")
    # No transfer through an unshared child either. All extra acquisition
    # mechanisms are outside the admitted protocol.
    for k,t,c in all_events:
        if opened<=t<=end:
            require(not c.startswith(("io_uring_setup(","io_uring_enter(","io_uring_register(","pidfd_getfd("))
                    and not (c.startswith(("sendmsg(","recvmsg(","sendmmsg(","recvmmsg(")) and "SCM_RIGHTS" in c),
                    "unsupported descendant descriptor transfer")
    phases=1 if refusal is not None or admission is not None or retained_fault is not None or retained_changed else 2
    listings=[(t,c) for t,c in root if c.startswith(f'openat({tag}, ".", ')]
    require(len(listings)==phases and all(result_fd(c,path) not in (None,lease) and
                all(flag in c for flag in ("O_RDONLY","O_NOFOLLOW","O_CLOEXEC","O_DIRECTORY"))
                for t,c in listings),"wrong directory listing opens")
    relative=[]
    for t,c in root:
        if c.startswith(f"openat({tag},"):
            for name in ("anchor.lab","intent.lab","pack.lab"):
                if f', "{name}", ' in c:
                    require(start<t<end,"member open outside lease")
                    relative.append((name,t,c))
    require([n for n,_,_ in relative]==["anchor.lab","intent.lab","pack.lab"]*phases,
            "wrong snapshot member sequence")
    for i,(t,c) in enumerate(listings):
        require((start if i==0 else relative[i*3-1][1])<t<relative[i*3][1],
                "directory listing outside snapshot phase")
    pack_opens=[(t,c) for n,t,c in relative if n=="pack.lab"]
    present=bool(verifiers)
    require(len(verifiers)==(phases-int(first_absent)-int(second_absent) if present else 0) and (refusal is None or present),
            "wrong verifier phase count")
    permitted={(pid,t,c) for t,c in pack_opens}
    actual={(k,t,c) for k,t,c in all_events if c.startswith(OPEN) and
            (f"<{packpath}>" in c or f'"{packpath}"' in c or
             (f"<{path}>" in c and '"pack.lab"' in c))}
    require(actual==permitted,"unexpected Pack pathname open")
    used=set();phase_rows=[];accounted=set()
    pack_events=[(k,t,c) for k,t,c in all_events if f"<{packpath}>" in c and not c.startswith(OPEN)]
    for i,(opent,openc) in enumerate(pack_opens):
        phase_refusal=second_fault if second_snapshot and i==1 else refusal
        require(all(flag in openc for flag in ("O_RDONLY","O_NONBLOCK","O_NOFOLLOW","O_CLOEXEC")),
                "wrong Pack open flags")
        if admission is not None:
            require(not any(c.startswith(("execve(","execveat(")) and '"pack-observation-fd"' in c
                            for _,_,c in all_events),"verifier started before admission")
            require(len([k for k in parents if k not in owners])==1,
                    "unexpected admission descendants")
            if admission in ("symlink","dangling-symlink"):
                require(re.search(r"=\s+-1 ELOOP\b",openc) is not None and not pack_events,
                        "symlink admission did not refuse ELOOP")
                phase_rows.append(dict(present=True,admission=admission,open_errno="ELOOP",
                                       reads=[],checked_closes=0))
                continue
            fd=result_fd(openc,packpath)
            require(fd is not None and fd!=lease,"missing admitted-object descriptor")
            ptag=f"{fd}<{packpath}>"
            ops=[(k,t,c) for k,t,c in pack_events]
            # One fstat of the exact FD and one checked close, no read or
            # verifier, no retry or descriptor replacement.
            stats=[(k,t,c) for k,t,c in ops if stat_call(c,ptag)]
            closes=[(k,t,c) for k,t,c in ops if exact(c,f"close({ptag})")]
            require(len(ops)==2 and len(stats)==len(closes)==1 and
                    stats[0][0]==closes[0][0]==pid and opent<stats[0][1]<closes[0][1]<end,
                    "wrong admission stat/close lifecycle")
            for k,t,c in all_events:
                if k in owners and opent<t<=closes[0][1]:
                    protect(c,fd,ptag,allowed_fcntl=("F_GETFD","F_GETFL"))
                    if number(c,"close")==fd:
                        require(k==pid and t==closes[0][1] and exact(c,f"close({ptag})"),
                                "admission fd prematurely closed")
            accounted.update(ops)
            phase_rows.append(dict(present=True,admission=admission,fd=fd,stat=stats[0][2],
                                   reads=[],checked_closes=1))
            continue
        if not present or (second_absent and i==1) or (first_absent and i==0):
            require(re.search(r"=\s+-1 ENOENT\b",openc) is not None,"Pack absence not witnessed")
            if first_absent and i==0:
                checkpoint_time=absent_checkpoint_io(root,checkpoint,pid=int(pid),lease=lease,
                    first_open=opent,next_listing=listings[1][0],lease_close=end,fault=unstable)
            phase_rows.append(dict(present=False));continue
        fd=result_fd(openc,packpath)
        require(fd is not None and fd!=lease,"wrong retained Pack open")
        item=verifiers[i-int(first_absent)];vp=str(item["pid"]);ptag=f"{fd}<{packpath}>"
        require(item["fd"]==fd and vp in parsed and parents.get(vp) in owners and vp not in owners,
                "verifier is not fresh inherited child")
        vt=shared_tables(parsed,vp)
        require(not vt&owners and not vt&used,"aliased verifier task group")
        used.update(vt)
        limit=relative[(i+1)*3][1] if i+1<phases else end
        execs=[t for t,c in parsed[vp] if c.startswith("execve(") and
               '"pack-observation-fd"' in c and c.endswith("= 0")]
        require(len(execs)==1 and opent<execs[0]<limit,"wrong verifier exec phase")
        ex=execs[0]
        child_ops=sorted([(k,t,c) for k,t,c in pack_events if k in vt],key=lambda e:e[1])
        parent_ops=sorted([(k,t,c) for k,t,c in pack_events if k in owners and opent<t<limit],
                          key=lambda e:e[1])
        accounted.update(child_ops);accounted.update(parent_ops)
        child_close=[t for k,t,c in child_ops if exact(c,f"close({ptag})")]
        parent_close=[t for k,t,c in parent_ops if exact(c,f"close({ptag})")]
        require(len(child_close)==len(parent_close)==1,"wrong Pack checked close count")
        cc,pc=child_close[0],parent_close[0]
        require(ex<cc<pc<limit,"wrong Pack descriptor lifetime")
        exitcode=1 if phase_refusal else 0
        exits=[t for t,c in parsed[vp] if re.fullmatch(r"exit_group\("+str(exitcode)+r"\)\s+= \?",c)]
        require(len(exits)==1 and cc<exits[0]<pc,"wrong verifier exit lifecycle")
        child_exit=exits[0]
        for k,t,c in all_events:
            if k in owners and opent<t<=pc:
                protect(c,fd,ptag,allowed_fcntl=("F_GETFD","F_GETFL"))
                if number(c,"close")==fd:
                    require(t==pc and exact(c,f"close({ptag})"),"retained fd prematurely closed")
            if k in vt and opent<t<=cc:
                # The Popen child may close unrelated descriptors before exec.
                # Protect explicit FD operations throughout, table operations
                # after exec when the inherited descriptor is being verified.
                if t>=ex or c.startswith(DUP+("fcntl(",)):
                    protect(c,fd,ptag,allowed_fcntl=("F_GETFD","F_GETFL","F_SETFD"))
                if number(c,"close")==fd:
                    require(t==cc and exact(c,f"close({ptag})"),"inherited fd prematurely closed")
                if number(c,"fcntl")==fd and "F_SETFD" in c:
                    require(re.fullmatch(r"fcntl\("+re.escape(ptag)+r", F_SETFD, (?:0|FD_CLOEXEC)\)\s+= 0",c)
                            is not None,"unexpected inherited fd flags")
        actual_reads=[]
        for k,t,c in child_ops:
            require(opent<t<=cc,"verifier Pack operation outside fd lifetime")
            if c.startswith(READ):
                require(ex<t<cc,"verifier read outside exec lifetime")
                actual_reads.append(c if phase_refusal in TARGETS else positioned(c,ptag))
            elif c.startswith("lseek("):
                require(re.fullmatch(r"lseek\("+re.escape(ptag)+r", 0, SEEK_CUR\)\s+= 0",c)
                        is not None,"unexpected verifier seek")
            else:
                require(exact(c,f"close({ptag})") or number(c,"fcntl")==fd,
                        "unexpected verifier Pack operation")
        if phase_refusal in TARGETS:
            native_reads=native_plan(actual_reads,ptag,phase_refusal)
        else:
            want=((65496,40),) if phase_refusal=="process-prefix" else ((65809,40),) if phase_refusal=="truncated" else FULL[:FAILURE_COUNTS[phase_refusal]] if phase_refusal else FULL
            require(tuple(actual_reads)==want,"wrong verifier read boundary")
            native_reads=None
        parent_reads=[];seeks=[]
        for k,t,c in parent_ops:
            require(k==pid and child_exit<t<=pc,"parent Pack operation before verifier exit")
            if c.startswith(READ):
                parent_reads.append(c if retained_fault is not None else sequential(c,ptag))
            elif c.startswith("lseek("):
                require(exact(c,f"lseek({ptag}, 0, SEEK_SET)"),"wrong retained seek")
                seeks.append(t)
            else:
                require(exact(c,f"close({ptag})"),"unexpected retained Pack operation")
        if retained_fault is not None:
            parent_reads=retained_plan(parent_reads,ptag,retained_fault)
            require(len(seeks)==1,"missing retained seek")
        else:
            require(parent_reads==([] if phase_refusal else [65536,314,0]) and
                    len(seeks)==(0 if phase_refusal else 1),"wrong retained reread or EOF")
        if not phase_refusal:
            first_read=next(t for _,t,c in parent_ops if c.startswith(READ))
            require(child_exit<seeks[0]<first_read<pc,"wrong retained reread order")
        if checkpoint is not None and i==0:
            if second_snapshot:
                checkpoint_time=snapshot_checkpoint_io(root,checkpoint,pid=int(pid),lease=lease,fd=fd,
                    verifier_pid=int(vp),first_close=pc,next_listing=listings[1][0],
                    lease_close=end,fault=second_fault is not None or unstable)
            else:
                checkpoint_time=checkpoint_io(root,checkpoint,pid=int(pid),lease=lease,fd=fd,
                    verifier_pid=int(vp),child_exit=child_exit,seek=seeks[0],close=pc,
                    lease_close=end,fault=retained_fault is not None or retained_changed)
        phase_rows.append(dict(present=True,fd=fd,verifier_pid=int(vp),reads=native_reads if native_reads is not None else [list(v) for v in actual_reads],
                               retained_reads=parent_reads,checked_closes=2))
    if unstable or first_absent or retained_changed:
        require({k for k,t,c in all_events if c.startswith("execve(") and
                 '"pack-observation-fd"' in c and c.endswith("= 0")}==
                {str(v["pid"]) for v in verifiers},"unexpected instability verifier exec")
    require(accounted==set(pack_events) and all(start<t<end for _,t,_ in pack_events),
            "unaccounted Pack operation")
    if gap:
        require(present and phases==2 and len(locks)==3 and
                pack_opens[0][0]<locks[1][1]<locks[2][1]<listings[1][0] and
                all(t<locks[1][1] for k,t,c in pack_events
                    if k in owners and pack_opens[0][0]<t<relative[3][1]),
                "unlock control not between completed snapshots")
    writes=[t for t,c in root if number(c,"write")==1]
    if checkpoint is not None:
        writes=[t for t in writes if t!=checkpoint_time]
    if refusal or admission is not None or retained_fault is not None or second_fault is not None or unstable or retained_changed:
        require(not writes and any(t>end and re.fullmatch(r"exit_group\(1\)\s+= \?",c)
                                   for t,c in root),"wrong refused observer exit")
    else:
        require(bool(writes) and all(t>end for t in writes),"observer emitted before release")
    result=dict(pid=int(pid),lease_fd=lease,continuous=not gap,phases=phase_rows,
                descendants=len(parsed)-1,unlock_between_snapshots=gap)
    if checkpoint is not None:
        result["checkpoint_verified"]=True
        result["retained_fault"]=retained_fault
        if retained_changed:
            result["retained_changed"]=True
        if second_snapshot:
            result["second_snapshot_checkpoint"]=True
            result["second_fault"]=second_fault
        if first_absent:
            result["first_absent"]=True
            result["second_absent"]=second_absent
        if unstable:
            result["unstable"]=True
            result["second_absent"]=second_absent
    return result
