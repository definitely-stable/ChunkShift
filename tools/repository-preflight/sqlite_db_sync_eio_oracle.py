"""Bounded native database-page writeback EIO evidence; no backend imports."""
import json
import re
import struct

from protected_ref_plan import req, command, NONCLAIMS as BASE_NONCLAIMS
from resource_fencing_oracle import initial, expected, invariant

BLOCK = 4096
SIZE = 16*1024*1024
QUALIFICATION = "SQLITE_DATABASE_SYNC_EIO_ONLY"
NONCLAIMS = dict(BASE_NONCLAIMS, device_persistence_qualified=False,
                 windows_ordering_qualified=False, journal_fault_qualified=False,
                 directory_fault_qualified=False, post_fault_recovery_qualified=False)
SETUP = (command("activate","A"), command("prepare","gA"))
COMMAND = command("normal",req())
PREFIX = ["entry","before-begin","locked","after-ref","after-record","before-commit"]
CONFIG = dict(journal_mode="delete",synchronous=2,foreign_keys=1,query_only=0,busy_timeout=10000)
CALL = re.compile(r"([a-zA-Z0-9_]+)\((.*)\)\s+= (.*)")
FD = re.compile(r"(\d+)<([^<>]+)>")
FIRST = re.compile(r"(close|write|writev|pwrite64|pwritev|pwritev2|fsync|fdatasync|ftruncate|read|readv|pread64|preadv|preadv2|fcntl|fstat|dup|dup2|dup3)\((\d+)(?=[<,)])")
MARK = re.compile(r'1(?:<[^>]+>)?, "CS_MARK:([a-z-]+)\\n", (\d+)')
META = {"access","faccessat","faccessat2","stat","lstat","statx",
        "newfstatat","fstatat64","fstat","readlink","readlinkat","getcwd"}
READ = {"read","readv","pread64","preadv","preadv2","fcntl"}
CWD = r"AT_FDCWD(?:</[A-Za-z0-9_./-]*>)?"


def need(ok,message):
    if not ok:
        raise AssertionError(message)


def canonical(obj):
    return json.dumps(obj,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False).encode("ascii")


def prediction():
    state=initial()
    for c in SETUP:
        state,status=expected(state,c["mode"],c["arg"])
        need(status in ("ACTIVATED","PREPARED"),"setup oracle")
    after,status=expected(state,COMMAND["mode"],COMMAND["arg"])
    invariant(state)
    invariant(after)
    need(status=="MODEL_COMMITTED","publication oracle")
    return state,after


def extent(buffer):
    """Page zero may be part of a larger allocated ordinary extent."""
    need(len(buffer)==88,"FIEMAP buffer")
    need(struct.unpack_from("<QQIIII",buffer)==(0,BLOCK,0,1,1,0),"FIEMAP header")
    logical,physical,length,r0,r1,flags,r2,r3,r4=struct.unpack_from("<QQQQQIIII",buffer,32)
    need(logical==0 and length>=BLOCK and length%BLOCK==0 and physical%BLOCK==0
         and 0<physical and physical+length<=SIZE and physical+BLOCK<SIZE
         and flags in (0,1) and not (r0 or r1 or r2 or r3 or r4),"unsupported allocated extent")
    return physical


def tables(identity,target):
    need(re.fullmatch(r"[0-9]+:[0-9]+",identity) is not None,"loop identity")
    need(type(target) is int and 0<target and target%BLOCK==0 and target+BLOCK<SIZE,"target bounds")
    first=target//512
    limit=SIZE//512
    linear=f"0 {limit} linear {identity} 0"
    fault=f"0 {first} linear {identity} 0 {first} 8 error {first+8} {limit-first-8} linear {identity} {first+8}"
    return linear,fault


def reply_expected(fault):
    return dict(status="UNKNOWN" if fault else "MODEL_COMMITTED",
                sqlite_error="SQLITE_IOERR_FSYNC" if fault else None,
                error_stage="commit" if fault else None,config=CONFIG)


def result_code(result):
    if re.fullmatch(r"\d+",result):
        return int(result)
    m=re.fullmatch(r"-1 ([A-Z][A-Z0-9_]+) \([^)]*\)",result)
    need(m is not None,"unsupported syscall result: "+result[:100])
    return m[1]


def trace_events(raw,directory,mode,partial=False):
    """Track every selected target I/O and lifetime, including rollback tail.

    Metadata probes are retained in the original trace; expected missing
    files/non-symlink probes are not treated as data I/O failures.
    """
    need(mode in ("control","fault") and re.fullmatch(r"/[A-Za-z0-9_./-]+",directory)
         and not directory.endswith("/"),"trace identity")
    need(len(raw)<=4*1024*1024,"trace cap")
    db=directory+"/resource.db"
    journal=db+"-journal"
    objects={directory:"directory",db:"db",journal:"journal"}
    events=[]
    active={}
    for line in raw.splitlines():
        fd_call=FIRST.match(line)
        launch=line.startswith(("execve(","execveat("))
        marker=line.startswith("write(1") and "CS_MARK:" in line
        if not (launch or marker or directory in line or (fd_call and fd_call[2] in active)):
            continue
        m=CALL.fullmatch(line)
        need(m is not None,"incomplete target syscall: "+line[:160])
        name,args,result=m.groups()
        if launch:
            pattern=(r'"[^"]*/run_sqlite_db_sync_eio\.py", "--worker", "'+
                     re.escape(db)+r'", "'+mode+r'"\],')
            need(not events and name=="execve" and result=="0" and re.search(pattern,args),
                 "worker exec binding")
            events.append(["launch",mode])
            continue
        if marker:
            m=MARK.fullmatch(args)
            need(name=="write" and m is not None,"marker")
            phase,count=m.groups()
            need(int(count)==len("CS_MARK:"+phase+"\n") and result==count,"marker write")
            events.append(["mark",phase])
            continue
        if name in META:
            # Successful stat/readlink probes may return a nonnumeric form;
            # only expected probe errors are omitted from the I/O witness.
            if result.startswith("-1 ") and not result.startswith(("-1 ENOENT ","-1 EINVAL ")):
                events.append(["error","metadata",name,result_code(result)])
            continue
        if name in ("open","openat"):
            patharg=re.fullmatch((CWD+r', ' if name=="openat" else "")+
                                r'"([^"]+)", (.+)',args)
            need(patharg is not None and patharg[1] in objects,"target open arguments")
            path,flags=patharg.groups()
            kind=objects[path]
            if result.startswith("-1 "):
                events.append(["error",kind,name,result_code(result)])
                continue
            fd=FD.fullmatch(result)
            need(fd is not None and fd[2]==path and fd[1] not in active,"target open identity")
            if kind=="db":
                need("O_CREAT" not in flags and "O_TRUNC" not in flags and "O_RDWR" in flags,
                     "unexpected database open")
            elif kind=="directory":
                need("O_RDONLY" in flags and "O_CREAT" not in flags and "O_TRUNC" not in flags,
                     "directory open flags")
            else:
                need("O_TRUNC" not in flags,"journal truncate-on-open")
            active[fd[1]]=path
            events.append(["open",kind,int(fd[1]),flags])
            continue
        if name in ("unlink","unlinkat"):
            direct=name=="unlink" and args=='"'+journal+'"'
            at=name=="unlinkat" and re.fullmatch(CWD+r', "'+re.escape(journal)+r'", 0',args)
            need(direct or at,"unexpected unlink")
            events.append(["unlink","journal",result_code(result)])
            continue
        m=FD.match(args)
        need(m is not None,"unbound target descriptor: "+line[:160])
        fd,path=m.groups()
        need(path in objects and active.get(fd)==path,"descriptor lifetime/path")
        kind=objects[path]
        tail=args[m.end():]
        if name=="fcntl":
            lock_command=re.match(r", (F_[A-Z0-9_]+)(?:,|$)",tail)
            need(lock_command is not None and lock_command[1] in
                 ("F_GETFD","F_SETFD","F_GETFL","F_GETLK","F_SETLK","F_SETLKW",
                  "F_GETLK64","F_SETLK64","F_SETLKW64"),"unsupported descriptor control")
            hexflags=re.fullmatch(r"0x([0-9a-f]+) \(flags [^)]*\)",result)
            if hexflags:
                need(lock_command[1] in ("F_GETFD","F_GETFL"),"unexpected flag result")
                code=int(hexflags[1],16)
            else:
                code=result_code(result)
        else:
            code=result_code(result)
        if name=="close":
            need(not tail and code==0,"unchecked close")
            del active[fd]
            events.append(["close",kind,int(fd)])
        elif name in ("fsync","fdatasync"):
            need(not tail and (code==0 or isinstance(code,str)),"sync arguments/result")
            events.append(["sync",kind,int(fd),name,code])
        elif name=="pwrite64":
            size=re.search(r", (\d+), (\d+)$",tail)
            need(kind in ("db","journal") and size is not None,"pwrite arguments")
            count,offset=map(int,size.groups())
            need(count>0 and (isinstance(code,str) or 0<=code<=count),"pwrite result")
            events.append(["write",kind,int(fd),count,offset,code])
        elif name=="ftruncate":
            need(kind in ("db","journal") and re.fullmatch(r", \d+",tail),"truncate arguments")
            events.append(["truncate",kind,int(fd),int(tail[2:]),code])
        elif name in READ:
            events.append(["read-or-lock",kind,int(fd),name,code])
        else:
            raise AssertionError("unexpected target syscall: "+line[:160])
    need(events and events[0]==["launch",mode],"missing exec")
    need(partial or not active,"target descriptors not closed")
    return events


def marks(events):
    return [e[1] for e in events if e[0]=="mark"]


def failed(e):
    if e[0]=="error":
        return True
    if e[0]=="write":
        return e[-1]!=e[3]
    if e[0] in ("sync","unlink","truncate","read-or-lock"):
        return isinstance(e[-1],str)
    return False


def checkpoint(events):
    need(marks(events)==PREFIX,"checkpoint markers")
    need(not any(failed(e) or e[:2] in (["write","db"],["sync","db"],["truncate","db"],
                                       ["unlink","journal"]) for e in events),
         "database dirtied or error before fault release")
    need(sum(e[:2]==["open","db"] for e in events)==1 and
         sum(e[:2]==["open","journal"] for e in events)==1,"checkpoint open population")
    journal=next(e for e in events if e[:2]==["open","journal"])
    need("O_CREAT" in journal[3] and "O_RDWR" in journal[3],"initial journal open flags")
    need(events[-1]==["mark","before-commit"],"checkpoint boundary")


def qualify(events,parked,fault):
    checkpoint(parked)
    need(events[:len(parked)]==parked,"parked trace prefix differs")
    phases=PREFIX+["released"]+([] if fault else ["after-commit"])+["returned"]
    need(marks(events)==phases and events[-1]==["mark","returned"],"transaction lifecycle")
    release=events.index(["mark","released"])
    returned=len(events)-1
    errors=[i for i,e in enumerate(events) if failed(e)]
    syncs=[i for i,e in enumerate(events) if e[:2]==["sync","db"]]
    need(syncs,"missing DB synchronization")
    boundary=syncs[0]
    dbwrites=[i for i,e in enumerate(events[:boundary]) if e[:2]==["write","db"]]
    journals=[i for i,e in enumerate(events[:boundary]) if e[:2]==["write","journal"]]
    jsyncs=[i for i,e in enumerate(events[:boundary]) if e[:2]==["sync","journal"] and e[-1]==0]
    need(dbwrites and journals and jsyncs and release<min(dbwrites)
         and max(journals)<max(jsyncs)<min(dbwrites)<=max(dbwrites)<boundary<returned,
         "journal/DB ordering")
    fd=events[boundary][2]
    need(all(events[i][2]==fd and events[i][3]==BLOCK and events[i][4]%BLOCK==0
             and events[i][-1]==BLOCK for i in dbwrites),"DB page writes")
    need(sum(events[i][4]==0 for i in dbwrites)==1,"missing/duplicate selected page write")
    need(not any(e[0] in ("unlink","truncate") for e in events[:boundary]),"early unlink/truncate")
    if fault:
        need(errors and errors[0]==boundary and events[boundary][-1]=="EIO",
             "first failure must be real DB sync EIO")
        # Engine rollback/close tail is recorded, not an application retry
        # and not interpreted as successful recovery.
    else:
        end=events.index(["mark","after-commit"])
        unlink=[i for i,e in enumerate(events) if e[:2]==["unlink","journal"]]
        need(not errors and len(syncs)==1 and len(unlink)==1 and boundary<unlink[0]<end
             and not any(e[0]=="truncate" for e in events)
             and not any(e[:2] in (["write","db"],["write","journal"],["sync","directory"])
                         for e in events[boundary+1:]),"positive commit ordering")
    return dict(first_db_sync=events[boundary][3],errno="EIO" if fault else None,
                successful_db_writes_before_sync=len(dbwrites),selected_offset=0,
                subsequent_io_errors=len(errors)-int(fault),
                tail=events[boundary+1:],application_retry=False)


def page_witness(before,physical,after,fault):
    need(len(before)>=BLOCK and len(before)%BLOCK==0 and
         before[:16]==b"SQLite format 3\0" and before[16:18]==b"\x10\x00" and
         len(physical)==BLOCK,"database page geometry")
    if fault:
        need(after is None and physical==before[:BLOCK],"selected physical page changed")
    else:
        need(after is not None and len(after)==len(before) and
             after[:BLOCK]!=before[:BLOCK] and physical==after[:BLOCK],"control physical page")
