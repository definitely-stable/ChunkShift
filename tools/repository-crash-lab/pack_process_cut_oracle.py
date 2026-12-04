"""Independent expected process cuts, no live ACK or adoption."""
import re
import os
import stat
from integrated_crash_oracle import NAME,check_candidate,check_marker,require,sha

CASES={
    "before-create":("CreateExclusive:before","absent","INTENT_PACK_ABSENT"),
    "after-create":("CreateExclusive:after","prefix","REFUSED_EMPTY"),
    "partial-write":("WriteVerifiedObject:partial","prefix","REFUSED_PREFIX"),
    "after-close":("CloseWriter:after","exact","INTENT_PACK_EXACT"),
    "prepared":("Prepared","exact","INTENT_PACK_EXACT"),
}
MODES=tuple(s+"-"+n for s in ("sha256","blake3") for n in CASES)


def check_cut(name,marker,actual,raw,exitcode,tail):
    boundary,kind,verdict=CASES[name]
    check_marker(boundary,marker)
    require(exitcode==-9 and tail=="" and marker["pack_sha256"]==sha(raw),
            "not a killed preparation at exact boundary")
    require(check_candidate(boundary,actual,raw)==kind,"unexpected actual cut bytes")
    return verdict


def logical_capture(state):
    require(set(state["members"]) in ({"anchor.lab","intent.lab"},
            {"anchor.lab","intent.lab",NAME}),"unexpected physical preparation namespace")
    return dict(state,members={("pack.lab" if n==NAME else n):v for n,v in state["members"].items()})


def project(traces,path):
    """Project only one canonical basename; retain original trace separately.

    No operation, FD, result, timestamp, or payload is changed. Rewrite the
    exact path annotations and the relative open argument of this candidate.
    A real pack.lab pathname or open is explicitly rejected.
    """
    prefix=str(path)+"/"
    real=prefix+NAME
    alias=prefix+"pack.lab"
    result={}
    for task,text in traces.items():
        lines=[]
        for line in text.splitlines():
            require(alias not in line and not re.search(
                r'openat\(\d+<'+re.escape(str(path))+r'>, "pack\.lab",',line),
                "unexpected physical pack.lab alias")
            line=line.replace("<"+real+">","<"+alias+">").replace('"'+real+'"','"'+alias+'"')
            line=re.sub(r'(openat\(\d+<'+re.escape(str(path))+r'>, )"'+re.escape(NAME)+r'"',
                        r'\1"pack.lab"',line)
            lines.append(line)
        result[task]="\n".join(lines)
    return result


def fdinfo(text):
    fields={}
    locks=[]
    for line in text.splitlines():
        key,sep,value=line.partition(":")
        require(bool(sep),"invalid fdinfo line")
        if key=="lock":
            locks.append(value.strip())
        else:
            require(key not in fields,"duplicate fdinfo field")
            fields[key]=value.strip()
    require({"pos","flags","mnt_id","ino"}<=set(fields),"missing fdinfo fields")
    return dict(pos=int(fields["pos"]),flags=int(fields["flags"],8),
                mount=int(fields["mnt_id"]),ino=int(fields["ino"]),locks=locks)


def check_worker_inventory(name,inventory,lease,path,state):
    """Bounded parked worker table, not a reconstruction of every OFD."""
    require(name in CASES and type(lease) is int and lease>2 and str(lease) in inventory,
            "wrong parked worker lease")
    directory=state["directory"]["inode"]
    candidate=state["members"].get(NAME)
    members={tuple(v["inode"]):n for n,v in state["members"].items()}
    dirs=[];writers=[]
    for fd,row in inventory.items():
        require(fd.isdecimal() and str(int(fd))==fd and
                type(row["target"]) is str and len(row["inode"])==2,"wrong inventory row")
        ident=row["inode"]
        in_scope=ident==directory or tuple(ident) in members or (
            row["target"]==str(path) or row["target"].startswith(str(path)+"/"))
        if not in_scope:
            continue
        require("fdinfo" in row,"missing fixture fdinfo")
        info=fdinfo(row["fdinfo"])
        require(info["ino"]==ident[1] and info["mount"]>0 and info["flags"]&os.O_CLOEXEC,
                "fixture descriptor provenance differs")
        if ident==directory:
            require(row["target"]==str(path) and stat.S_ISDIR(row["mode"]) and
                    info["flags"]&os.O_ACCMODE==os.O_RDONLY and info["flags"]&os.O_DIRECTORY,
                    "wrong preparation directory descriptor")
            dirs.append((int(fd),info))
        else:
            require(candidate is not None and ident==candidate["inode"] and
                    row["target"]==str(path)+"/"+NAME and stat.S_ISREG(row["mode"]) and
                    row["mode"]==candidate["mode"] and row["size"]==candidate["size"] and
                    row["nlink"]==candidate["nlink"]==1 and
                    info["flags"]&os.O_ACCMODE==os.O_WRONLY,
                    "unexpected preparation member descriptor")
            writers.append((int(fd),info))
    leases=[(n,i) for n,i in dirs if n==lease]
    require(len(leases)==1 and len(leases[0][1]["locks"])==1 and
            re.search(r"\bFLOCK\s+ADVISORY\s+WRITE\b",leases[0][1]["locks"][0]),
            "missing inherited exclusive lease")
    lease_info=leases[0][1]
    parents=[(n,i) for n,i in dirs if n!=lease]
    require(len(parents)==int(name!="prepared") and
            all(not i["locks"] and i["mount"]==lease_info["mount"] for _,i in parents),
            "wrong preparation parent handle lifetime")
    expect_writer=name in ("after-create","partial-write")
    require(len(writers)==int(expect_writer) and
            all(i["mount"]==lease_info["mount"] for _,i in writers),
            "wrong parked writer lifetime")
    require((candidate is not None)==(name!="before-create"),"wrong parked candidate presence")
    return dict(lease_fd=lease,parent_fd=parents[0][0] if parents else None,
                writer_fd=writers[0][0] if writers else None,
                owner_inode=candidate["inode"][1] if candidate else 0,
                mount=lease_info["mount"],writer_present=expect_writer)


def check_held_after_kill(before,after,ino):
    old=fdinfo(before);new=fdinfo(after)
    require(old==new and new["ino"]==ino and new["pos"]==0 and
            len(new["locks"])==1 and re.search(r"\bFLOCK\s+ADVISORY\s+WRITE\b",new["locks"][0]) and
            new["flags"]&os.O_CLOEXEC,"supervisor lease changed across worker death")
    return True
