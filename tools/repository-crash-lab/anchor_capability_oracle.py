"""Independent positive native syscall witness for the anchor controller.

Only the controller PID trace is admitted, not child or unrelated traces.
Exact directory/file paths, same fd lifetime, real renameat2 and barriers.
"""
import re
from integrated_crash_oracle import require


def witness(trace,path):
    # Ignore unrelated runtime/ledger traffic; all anchor name opens and
    # renames, and the directory barrier after each install, are checked.
    parent=str(path)
    current=parent+"/anchor.lab"
    lines=[line.strip() for line in trace.splitlines()]
    events=[]
    temps=[f"{parent}/anchor-{n}.tmp" for n in range(3)]
    def fd(line,name):
        m=re.search(r"(\d+)<"+re.escape(name)+r">",line)
        require(m is not None,"missing fd annotation")
        return int(m[1])
    for line in lines:
        if "renameat2(" in line and f"<{parent}>" in line:
            m=re.search(r'renameat2\((\d+)<'+re.escape(parent)+r'>, "anchor-(\d+)\.tmp", (\d+)<'+
                        re.escape(parent)+r'>, "anchor\.lab", (RENAME_NOREPLACE|0)\)\s+= 0$',line)
            require(m is not None and m[1]==m[3],"unexpected anchor rename")
            events.append(("rename",int(m[1]),int(m[2]),m[4]))
        elif f"<{parent}>" in line and "flock(" in line:
            require(re.search(r"flock\(\d+<"+re.escape(parent)+r">, LOCK_EX\|LOCK_NB\)\s+= 0$",line) is not None,
                    "unexpected controller lease")
            events.append(("lock",fd(line,parent)))
        elif f"<{parent}>" in line and "fsync(" in line:
            require(re.search(r"fsync\(\d+<"+re.escape(parent)+r">\)\s+= 0$",line) is not None,
                    "parent fsync failed")
            events.append(("parent-sync",fd(line,parent)))
        elif f"<{parent}>" in line and "close(" in line:
            require(re.search(r"close\(\d+<"+re.escape(parent)+r">\)\s+= 0$",line) is not None,
                    "parent close failed")
            events.append(("parent-close",fd(line,parent)))
        else:
            for n,temp in enumerate(temps):
                if f"<{temp}>" not in line:
                    continue
                handle=fd(line,temp)
                if "openat(" in line:
                    flags=line.split(f'"anchor-{n}.tmp", ',1)[-1].split(")",1)[0]
                    if "O_WRONLY" in flags:
                        require("O_CREAT" in flags and "O_EXCL" in flags and "O_NOFOLLOW" in flags and
                                "O_TRUNC" not in flags,"unsafe temporary creation")
                        kind="create"
                    else:
                        require("O_RDONLY" in flags and "O_NOFOLLOW" in flags and
                                "O_CREAT" not in flags,"unsafe temporary read")
                        kind="reader"
                elif "write(" in line:
                    require(re.search(r", 160\)\s+= 160$",line) is not None,"wrong anchor write")
                    kind="write"
                elif "fsync(" in line:
                    require(re.search(r"\)\s+= 0$",line) is not None,"file fsync failed")
                    kind="sync"
                elif "close(" in line:
                    require(re.search(r"\)\s+= 0$",line) is not None,"file close failed")
                    kind="close"
                elif "read(" in line:
                    require(re.search(r", 161\)\s+= 160$",line) is not None or
                            re.search(r", 1\)\s+= 0$",line) is not None,"unexpected temporary read")
                    kind="read" if line.endswith("= 160") else "eof"
                else:
                    raise ValueError("unexpected temporary syscall: "+line)
                events.append((kind,handle,n))
    locks=[(i,e) for i,e in enumerate(events) if e[0]=="lock"]
    require(len(locks)==1,"missing exclusive lease")
    lock_index,lock=locks[0]
    renames=[(i,e) for i,e in enumerate(events) if e[0]=="rename"]
    require(len(renames)==3,"wrong rename count")
    for n,(index,rename) in enumerate(renames):
        require(rename[2:]==(n,"RENAME_NOREPLACE" if n==0 else "0") and index>lock_index,
                "wrong install mode/order")
        start=renames[n-1][0]+1 if n else lock_index+1
        before=[e for e in events[start:index] if len(e)==3]
        require([e[0] for e in before]==["create","write","sync","close","reader","read","eof","close"] and
                all(e[2]==n for e in before) and len({e[1] for e in before[:4]})==1 and
                len({e[1] for e in before[4:]})==1,"temporary lifecycle differs")
        end=renames[n+1][0] if n<2 else len(events)
        barriers=[e for e in events[index+1:end] if e[0]=="parent-sync"]
        require(barriers==[("parent-sync",rename[1])],"parent barrier differs")
        require(("parent-close",rename[1]) in events[index+1:end] and rename[1]!=lock[1],
                "parent lifetime differs")
    lease_closes=[i for i,e in enumerate(events) if e==("parent-close",lock[1]) and i>lock_index]
    require(lease_closes and lease_closes[0]>renames[-1][0],"lease released early")
    return dict(exclusive_installs=1,atomic_replaces=2,file_fsyncs=3,
                parent_fsyncs=3,temporary_readbacks=3,exclusive_lease=True)
