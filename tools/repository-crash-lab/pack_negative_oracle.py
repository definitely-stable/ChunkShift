"""Independent bounded physical Pack negative matrix; no recovery authority."""
import os
import re
from pathlib import Path
from integrated_crash_oracle import require,sha,fixture_witness
from pack_lease_trace_oracle import events,shared_tables,witness
from pack_observation_oracle import verify_inventory

ERRORS={
    "header":"Invalid header magic.",
    "payload":"Frame CRC32C mismatch.",
    "logical-key":"Frame logical digest mismatch.",
    "directory":"Invalid raw frame extent, encoding or flags.",
    "footer":"Invalid footer magic.",
    "trailer":"Trailer CRC32C mismatch.",
    "truncated":"Invalid trailer magic.",
}
MISMATCHES=("foreign-id","wrong-expected-id","wrong-digest","wrong-length")
CASES=("exact",*ERRORS,*MISMATCHES)
MODES=tuple(s+"-"+m for s in ("sha256","blake3") for m in CASES)


def offsets(raw):
    require(len(raw)==65850 and raw[:8]==b"CSRAWPK0" and
            raw[-104:-96]==b"CSRAWFT0" and raw[-40:-32]==b"CSRAWTR0",
            "unexpected pinned Pack geometry")
    return {"header":0,"payload":64,"logical-key":len(raw)-104-36+31,
            "directory":65610,"footer":len(raw)-104,"trailer":len(raw)-8,
            "foreign-id":16}


def fixture_check(name,pinned,actual,binding,fixture,suite):
    """Independently verify one controlled byte difference and expected binding."""
    require(name in CASES,"unknown case")
    fixture_witness(pinned,fixture,suite)
    expected=dict(transaction="01"*32,pack=fixture["pack_id"],digest=sha(pinned),length=len(pinned))
    if name=="wrong-expected-id":
        expected["pack"]=bytes([int(expected["pack"][:2],16)^1]).hex()+expected["pack"][2:]
    elif name=="wrong-digest":
        expected["digest"]=(bytes([int(expected["digest"][:2],16)^1]).hex()+expected["digest"][2:])
    elif name=="wrong-length":
        expected["length"]+=1
    require(binding==expected,"incorrect independent candidate binding")
    if name=="truncated":
        require(actual==pinned[:-1],"wrong truncation")
    elif name in offsets(pinned):
        pos=offsets(pinned)[name]
        require(len(actual)==len(pinned) and actual[:pos]==pinned[:pos] and
                actual[pos]==pinned[pos]^1 and actual[pos+1:]==pinned[pos+1:],
                "wrong single-byte mutation")
        if name=="logical-key":
            require(actual[-104-72:-104-40]<actual[-104-36:-104-4],
                    "logical-key mutation changed sorted order")
    else:
        require(actual==pinned,"unexpected physical mutation")
    if name=="foreign-id":
        changed=dict(fixture,pack_id=actual[16:48].hex(),sha256=sha(actual))
        fixture_witness(actual,changed,suite)
        require(changed["pack_id"]!=binding["pack"],"foreign identity not distinct")
    return dict(case=name,source_sha256=sha(pinned),actual_sha256=sha(actual),
                actual_length=len(actual),binding=binding,offset=offsets(pinned).get(name))


def verdict_check(name,code,out,err,reader_out,reader_err,emitted):
    require(name in CASES,"unknown case")
    if name in ERRORS:
        require(code==1 and out=="" and
                err.endswith("ValueError: actual Pack verifier failed\n") and
                "in verify_fd" in err and "in read_pack" in err,
                "observer refusal differs")
        require(reader_out=="" and reader_err.splitlines()[0:1]==
                ["System.IO.InvalidDataException: "+ERRORS[name]] and
                "RawPackReader." in reader_err,"wrong actual full-reader refusal")
        require(not emitted,"unexpected result or snapshot on refusal")
        return "REFUSED"
    require(code==0 and err=="" and reader_err=="","valid Pack observation failed")
    row=__import__("json").loads(out)
    want="PREPARED_PACK_EXACT_REVIEW" if name=="exact" else "PACK_MISMATCH"
    require(row["pair"]=="EXACT_OBSERVED_ONLY" and row["verdict"]==want and
            row["authority"]=="NONE" and row["stable_twice"] is True and
            row["lease_closed"] is True and row["owned"] is True and
            len(row["verifiers"])==2 and bool(emitted),"wrong valid Pack verdict")
    return want


def refusal_trace(traces,path,script,marker):
    """Read the actual failed observer trace, not an asserted success receipt."""
    parsed={str(k):events(v) if v.strip() else [] for k,v in traces.items()}
    roots=[k for k,ev in parsed.items() if ev and ev[0][1].startswith("execve(")
           and '"'+str(script)+'"' in ev[0][1] and ev[0][1].endswith("= 0")]
    require(len(roots)==1,"wrong observer trace root")
    pid=roots[0]; root=parsed[pid]; owners=shared_tables(parsed,pid)
    acq=re.compile(r"flock\((\d+)<"+re.escape(str(path))+r">, LOCK_EX\|LOCK_NB\)\s+= 0")
    locks=[(t,acq.fullmatch(c)) for t,c in root if acq.fullmatch(c)]
    require(len(locks)==1,"wrong refusal lease acquire")
    start,match=locks[0]; fd=int(match[1]);tag=f"{fd}<{path}>"
    close=re.compile(r"close\("+re.escape(tag)+r"\)\s+= 0")
    ends=[t for t,c in root if close.fullmatch(c)]
    require(len(ends)==1 and start<ends[0],"wrong refusal lease close")
    end=ends[0]
    def call_fd(c,call):
        return re.match(re.escape(call)+r"\("+str(fd)+r"(?:<|,|\))",c) is not None
    for k in owners:
        for t,c in parsed[k]:
            if start<=t<=end:
                if call_fd(c,"flock"):
                    require(k==pid and t==start and acq.fullmatch(c),"extra lease flock")
                if call_fd(c,"close"):
                    require(k==pid and t==end and close.fullmatch(c),"extra lease close")
                require(not c.startswith(("close_range(","unshare(","execve(","execveat(","exit_group(")),
                        "lease table lifetime operation")
                if c.startswith(("dup(","dup2(","dup3(")):
                    args=re.match(r"\w+\((\d+)(?:<[^>]*>)?(?:,\s*(\d+)(?:<[^>]*>)?)?",c)
                    require(args is not None and fd not in
                            [int(x) for x in args.groups() if x is not None],"lease alias")
                if call_fd(c,"fcntl"):
                    require(re.match(r"fcntl\([^,]+,\s*F_GET(?:FD|FL)\)",c) is not None,
                            "lease descriptor fcntl")
    relative=[]
    for t,c in root:
        if c.startswith(f"openat({tag},"):
            for name in ("anchor.lab","intent.lab","pack.lab"):
                if f'"{name}"' in c:
                    require(start<t<end,"member open outside lease")
                    relative.append(name)
    require(relative==["anchor.lab","intent.lab","pack.lab"],"retry or missing first snapshot")
    vp=str(marker["pid"])
    require(vp in parsed and vp not in owners and any(start<t<end and
            c.startswith("execve(") and '"pack-observation-fd"' in c and c.endswith("= 0")
            for t,c in parsed[vp]),"missing actual verifier exec")
    vt=shared_tables(parsed,vp)
    require(not owners&vt,"shared observer/verifier table")
    packtag=f"{marker['fd']}<{path}/pack.lab>"
    read_calls=("read(","readv(","pread64(","preadv(","preadv2(")
    reads=[]; child_closes=[]; parent_closes=[]
    for k,ev in parsed.items():
        for t,c in ev:
            if k not in owners and c.startswith("flock(") and f"<{path}>" in c:
                require("LOCK_EX|LOCK_NB" in c and re.search(r"=\s+-1\s+(EAGAIN|EWOULDBLOCK)\b",c),
                        "unexpected descendant flock")
            if any(f"<{path}/{n}>" in c for n in ("anchor.lab","intent.lab","pack.lab")) and c.startswith(
                    ("open(","openat(","openat2(","close(","lseek(",*read_calls)):
                require(start<t<end,"member operation outside lease")
            if f"<{path}/pack.lab>" not in c:
                continue
            if k in vt:
                require(not c.startswith(("open(","openat(","openat2(")),"verifier reopened Pack")
                if c.startswith(read_calls):
                    require(c.startswith(tuple(call+packtag+"," for call in read_calls)),
                            "verifier read wrong descriptor")
                    reads.append(t)
                if re.fullmatch(r"close\("+re.escape(packtag)+r"\)\s+= 0",c):
                    child_closes.append(t)
            if k in owners:
                require(not c.startswith(read_calls),"observer fallback Pack read")
                if re.fullmatch(r"close\("+re.escape(packtag)+r"\)\s+= 0",c):
                    parent_closes.append(t)
    require(bool(reads) and len(child_closes)==len(parent_closes)==1 and
            start<min(reads)<=max(reads)<child_closes[0]<parent_closes[0]<end,
            "wrong actual failed verifier/retained descriptor lifetime")
    exit_one=re.compile(r"exit_group\(1\)\s+= \?")
    require(any(child_closes[0]<t<end and exit_one.fullmatch(c) for t,c in parsed[vp]),
            "missing verifier exit 1")
    require(any(t>end and exit_one.fullmatch(c) for t,c in root) and
            not any(c.startswith("write(1<") for _,c in root),"missing observer exit 1 or emitted result")
    return dict(pid=int(pid),lease_fd=fd,shared_table_tasks=sorted(map(int,owners)),
                member_opens=relative,verifier_pid=int(vp),verifier_reads=len(reads),
                child_close=True,retained_close=True,lease_closed=True,continuous=True)


def check_provenance(inventory,marker,before,path,held,child,lease):
    ident=before["members"]["pack.lab"]["inode"]
    parent=before["directory"]["inode"]
    verify_inventory(inventory,marker,parent,ident,path)
    require(marker==dict(kind="pack-verifier-ready",pid=marker["pid"],fd=marker["fd"],
            inode=ident[1],major=os.major(ident[0]),minor=os.minor(ident[0]),mount=marker["mount"]),
            "wrong marker identity")
    require(held["mnt_id"]==child["mnt_id"]==lease["mnt_id"]==str(marker["mount"]) and
            held["ino"]==child["ino"]==str(ident[1]) and lease["ino"]==str(parent[1]) and
            held["pos"]==child["pos"]=="0" and
            all(int(f["flags"],8)&os.O_CLOEXEC and int(f["flags"],8)&os.O_ACCMODE==os.O_RDONLY
                for f in (held,child)) and re.search(r"FLOCK\s+ADVISORY\s+WRITE",lease["lock"]),
            "wrong retained/inherited FD provenance")


def valid_trace(traces,row,path,script):
    return witness(traces,row,path,script)
