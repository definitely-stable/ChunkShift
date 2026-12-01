"""Independent positive native syscall witness for the anchor controller.

One controller PID trace, strict syscall-name parsing, held dirfd lifetimes,
exclusive bootstrap renameat2 and ordinary atomic renameat replacement.
"""
import re
from integrated_crash_oracle import require


def witness(trace,path):
    parent=str(path)
    current=parent+"/anchor.lab"
    temps=[f"{parent}/anchor-{n}.tmp" for n in range(3)]
    targets={current,*temps}
    # Parse syscall names before inspecting arguments. Source code loaded by
    # Python can contain strings that look like calls; never match those.
    calls=[]
    for raw in trace.splitlines():
        m=re.fullmatch(r"(?:\d+\.\d+ )?([a-zA-Z0-9_]+)\((.*)\)\s+= (.*)",raw.strip())
        if m:
            calls.append((m[1],m[2],m[3]))
        elif f"<{parent}>" in raw or any(f"<{p}>" in raw for p in targets):
            raise ValueError("unparsed target syscall")
    handles={}
    events=[]
    lease=None
    parent_fd=None
    n=0
    phase="lease"
    current_reads=[]
    temp_events=[]
    missing=[]
    current_open_count=0

    def tagged(arg):
        m=re.fullmatch(r"(\d+)<([^>]+)>",arg)
        return (int(m[1]),m[2]) if m else (None,None)

    def opened(args,result):
        m=re.fullmatch(r'([^,]+), "([^"]+)", ([A-Z0-9_|]+)(?:, 0[0-7]+)?',args)
        if not m:
            return None
        return (*tagged(m[1]),m[2],set(m[3].split("|")),*tagged(result))

    for call,args,result in calls:
        if call=="openat":
            v=opened(args,result)
            if not v:
                require(f"<{parent}>" not in args and not any(f"<{p}>" in result for p in targets),
                        "unparsed target open")
                continue
            root,rootpath,name,flags,fd,p=v
            if p==parent:
                require(fd not in handles and {"O_RDONLY","O_DIRECTORY","O_NOFOLLOW"}<=flags and
                        not flags&{"O_CREAT","O_TRUNC","O_WRONLY","O_RDWR"},"unsafe parent open")
                if phase=="lease":
                    require(lease is None,"duplicate lease open")
                    lease=fd
                else:
                    require(phase=="admission" and root==lease and name=="." and parent_fd is None,
                            "unexpected operation parent open")
                    parent_fd=fd
                    phase="check"
                    current_open_count=0
                    missing=[]
                    temp_events=[]
                handles[fd]=("dir",p,root)
                continue
            if rootpath==parent and (name=="anchor.lab" or re.fullmatch(r"anchor-\d+\.tmp",name)):
                require(root in (lease,parent_fd) and root in handles,"open on unowned parent")
                if result.startswith("-1 "):
                    require(result=="-1 ENOENT (No such file or directory)" and
                            {"O_RDONLY","O_NOFOLLOW"}<=flags and
                            not flags&{"O_CREAT","O_TRUNC","O_WRONLY","O_RDWR"},"unexpected failed open")
                    if name=="anchor.lab":
                        if root==parent_fd:
                            require(n==0 and phase in ("check","recheck"),"unexpected missing current")
                            missing.append(phase)
                            phase="create" if phase=="check" else "install"
                        else:
                            require(n==0 and phase=="admission","missing established anchor")
                    else:
                        require(root==parent_fd and phase=="post-read" and name==f"anchor-{n}.tmp",
                                "unexpected missing temporary name")
                        phase="verified"
                    continue
                require(p==parent+"/"+name and fd is not None and fd not in handles,"open result differs")
                if name=="anchor.lab":
                    require({"O_RDONLY","O_NOFOLLOW"}<=flags and
                            not flags&{"O_CREAT","O_TRUNC","O_WRONLY","O_RDWR"},"unsafe current open")
                    if root==parent_fd:
                        require(phase in ("check","recheck","post-sync"),"unexpected current reader")
                        require(n>0 or phase=="post-sync","genesis unexpectedly present")
                    else:
                        require(root==lease and phase=="admission","unexpected lease reader")
                    handles[fd]=("current",p,root)
                    current_reads=[]
                else:
                    require(root==parent_fd and name==f"anchor-{n}.tmp","wrong temporary open")
                    if phase=="create":
                        require({"O_WRONLY","O_CREAT","O_EXCL","O_NOFOLLOW"}<=flags and
                                not flags&{"O_TRUNC","O_RDWR"},"unsafe temporary creation")
                        kind="writer"
                        phase="temp-write"
                    else:
                        require(phase=="temp-reader" and {"O_RDONLY","O_NOFOLLOW"}<=flags and
                                not flags&{"O_CREAT","O_TRUNC","O_WRONLY","O_RDWR"},"unsafe temp reader")
                        kind="reader"
                        phase="temp-read"
                    handles[fd]=(kind,p,root)
                continue
            require(p not in targets,"target opened outside relative namespace")
            continue
        if call in ("renameat","renameat2") and f"<{parent}>" in args:
            require(phase=="install" and parent_fd is not None and n<3,"unexpected install")
            want=f'{parent_fd}<{parent}>, "anchor-{n}.tmp", {parent_fd}<{parent}>, "anchor.lab"'
            require(result=="0" and ((n==0 and call=="renameat2" and args==want+", RENAME_NOREPLACE") or
                    (n>0 and call=="renameat" and args==want)),"wrong native install")
            events.append(call)
            phase="sync-parent"
            continue
        if call not in ("read","write","fsync","close","flock"):
            continue
        first=args.split(",",1)[0]
        fd,p=tagged(first)
        if p not in targets and p!=parent:
            continue
        require(fd in handles and handles[fd][1]==p,"unowned target descriptor")
        kind,_,root=handles[fd]
        if kind=="dir":
            if call=="flock":
                require(fd==lease and phase=="lease" and args==f"{fd}<{parent}>, LOCK_EX|LOCK_NB" and result=="0",
                        "wrong lease")
                phase="admission"
                events.append("lock")
            elif call=="fsync":
                require(fd==parent_fd and phase=="sync-parent" and result=="0","wrong parent barrier")
                phase="post-sync"
                events.append("parent-sync")
            elif call=="close":
                require(result=="0","failed directory close")
                if fd==parent_fd:
                    require(phase=="verified" and not any(v[2]==fd for v in handles.values() if v[0]!="dir"),
                            "premature parent close")
                    parent_fd=None
                    n+=1
                    phase="admission"
                    events.append("parent-close")
                else:
                    require(fd==lease and n==3 and phase=="admission" and parent_fd is None and len(handles)==1,
                            "premature lease close")
                    phase="done"
                    events.append("lease-close")
                del handles[fd]
            else:
                raise ValueError("unexpected directory syscall")
        elif kind=="writer":
            require(root==parent_fd,"wrong writer parent")
            if call=="write":
                require(phase=="temp-write" and args.endswith(", 160") and result=="160","wrong anchor write")
                phase="temp-sync"
            elif call=="fsync":
                require(phase=="temp-sync" and result=="0","wrong file barrier")
                phase="temp-close"
                events.append("file-sync")
            elif call=="close":
                require(phase=="temp-close" and result=="0","wrong writer close")
                del handles[fd]
                phase="temp-reader"
            else:
                raise ValueError("unexpected writer syscall")
        elif kind=="reader":
            require(root==parent_fd,"wrong temp read parent")
            if call=="read":
                if phase=="temp-read":
                    require(args.endswith(", 161") and result=="160","wrong temp bytes")
                    phase="temp-eof"
                else:
                    require(phase=="temp-eof" and args.endswith(", 1") and result=="0","wrong temp EOF")
                    phase="temp-read-close"
            else:
                require(call=="close" and phase=="temp-read-close" and result=="0","wrong temp reader close")
                del handles[fd]
                phase="recheck"
                events.append("temp-readback")
        else:
            require(kind=="current","unexpected handle kind")
            if call=="read":
                want=("161","160") if not current_reads else ("1","0")
                require(len(current_reads)<2 and args.endswith(", "+want[0]) and result==want[1],
                        "wrong current read/EOF")
                current_reads.append(result)
            else:
                require(call=="close" and result=="0" and current_reads==["160","0"],"wrong current close")
                del handles[fd]
                if root==parent_fd:
                    if phase=="check":
                        phase="create"
                    elif phase=="recheck":
                        phase="install"
                    else:
                        require(phase=="post-sync","wrong final current readback")
                        phase="post-read"
                        events.append("current-readback")
    expected=["lock"]
    for k in range(3):
        expected+=["file-sync","temp-readback","renameat2" if k==0 else "renameat",
                   "parent-sync","current-readback","parent-close"]
    expected+=["lease-close"]
    require(events==expected and phase=="done" and n==3 and not handles,"incomplete native lifecycle")
    return dict(exclusive_installs=1,atomic_replaces=2,file_fsyncs=3,
                parent_fsyncs=3,temporary_readbacks=3,exclusive_lease=True)
