"""Detached dentry qualification, separate from ordinary path trace semantics."""
import ast
import json
import os
import re
from decimal import Decimal
from integrated_crash_oracle import require,sha
from private_anchor_io import inode
from pack_instability_oracle import candidate as existing_candidate,transition as existing_transition
from pack_retained_instability_oracle import refusal,trace_bytes

CASES=("control","identical-replace","different-replace","remove")
MODES=tuple(s+"-"+m for s in ("sha256","blake3") for m in CASES)


def candidate(mode,raw,fixture,suite):
    require(mode in CASES,"unknown retained namespace case")
    return existing_candidate(mode,raw,fixture,suite)


def transition(mode,before,changed,first,second):
    require(mode in CASES,"unknown retained namespace case")
    return existing_transition(mode,before,changed,first,second)


def detached_capture(fd,old,raw,evidence,label):
    def metadata():
        st=os.fstat(fd)
        return dict(inode=list(inode(st)),mode=st.st_mode,nlink=st.st_nlink,
                    size=st.st_size,uid=st.st_uid,gid=st.st_gid,
                    mtime_ns=st.st_mtime_ns,ctime_ns=st.st_ctime_ns)
    before=metadata()
    require(before["nlink"]==0 and
            all(before[k]==old[k] for k in ("inode","mode","size","uid","gid","mtime_ns")),
            "detached inode metadata differs")
    data=os.pread(fd,len(raw),0)
    require(data==raw and os.pread(fd,1,len(raw))==b"" and metadata()==before,
            "detached inode bytes differ")
    with (evidence/("physical-"+label+"-detached.bin")).open("xb") as out:
        out.write(data)
    row=dict(before,sha256=sha(data))
    with (evidence/("physical-"+label+"-detached.json")).open("x") as out:
        json.dump(row,out)
    return row


def normalize(traces,path,checkpoint):
    """Only admit the exact root's five post-release deleted-FD syscalls.

    Keep original traces immutable. This projection supplies the previous
    strict lifecycle with its ordinary tag; it does not normalize other
    descriptors, aliases, processes, opens or operations.
    """
    m=checkpoint["marker"];pid=str(m["pid"]);fd=m["pack_fd"]
    plain=f"{fd}<{path}/pack.lab>"
    tags=(plain+"(deleted)",f"{fd}<{path}/pack.lab (deleted)>")
    # Recognize the pathname independently of the descriptor number.
    # An unexpected numeric FD or mixed annotation is not normalized.
    deleted_path=re.compile(r"\d+<"+re.escape(str(path)+"/pack.lab")+
                            r"(?:>\(deleted\)| \(deleted\)>)")
    release_pattern=r'^(\d+\.\d+)\s+read\(0<pipe:\['+str(checkpoint["pipes"]["stdin"])+r'\]>, "continue\\n", 64\)\s+= 9$'
    root=traces[pid].splitlines()
    releases=[x for l in root if (x:=re.fullmatch(release_pattern,l))]
    require(len(releases)==1,"missing detached release")
    release=Decimal(releases[0][1])
    operations=[]
    annotation=None
    projected={}
    for task,text in traces.items():
        lines=[]
        for line in text.splitlines():
            if deleted_path.search(line):
                hit=re.fullmatch(r'(\d+\.\d+\s+)(lseek|read|close)\(('+
                    "|".join(re.escape(tag) for tag in tags)+r')(?=[,)])(.*)',line)
                require(task==pid and hit is not None and Decimal(hit[1].strip())>release,
                        "unexpected detached descriptor operation")
                require(annotation is None or annotation==hit[3],"mixed detached annotation")
                annotation=hit[3]
                require(len(deleted_path.findall(line))==1,"multiple deleted descriptor annotations")
                operations.append((Decimal(hit[1].strip()),hit[2]))
                line=hit[1]+hit[2]+"("+plain+hit[4]
            elif task==pid and plain in line:
                # The original tag is allowed up to release only. A plain
                # path FD must not substitute for the detached description.
                require(Decimal(line.split()[0])<release,"nondeleted Pack FD after release")
            lines.append(line)
        projected[task]="\n".join(lines)
    require([op for _,op in sorted(operations)]==["lseek","read","read","read","close"],
            "wrong detached syscall sequence")
    require(len({t for t,_ in operations})==5,"ambiguous detached syscall order")
    return projected


def retained_bytes(root,traces,path,proof,raw):
    row=trace_bytes(root,traces,path,proof,raw,raw)
    tag=re.escape(f"{proof['phases'][0]['fd']}<{path}/pack.lab>")
    pattern=r'\d+\.\d+\s+read\('+tag+r', ("(?:[^"\\]|\\.)*"), 65536\)\s+= (\d+)'
    short=[]
    for line in root.splitlines():
        m=re.fullmatch(pattern,line)
        if m is not None:
            short.append((int(m[2]),ast.literal_eval("b"+m[1])))
    require(short==[(314,raw[65536:]),(0,b"")],"detached tail or EOF differs")
    return dict(row,tail_bytes=314,detached=True)
