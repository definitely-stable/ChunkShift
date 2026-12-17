"""Bounded file-set provenance and native reopen witness; no backend imports."""
import ast
import json
import re
import struct
from hashlib import sha256

from sqlite_reopen_extent import Image,B,SIZE,need
from sqlite_db_sync_eio_oracle import COMMAND,CONFIG,canonical,prediction,NONCLAIMS as BASE
from sqlite_journal_sync_eio_oracle import checksum,MAGIC,SECTOR,RECORD,db_offsets

QUALIFICATION="SQLITE_RESTORED_FILESET_RECONCILIATION_ONLY"
NONCLAIMS=dict(BASE,post_fault_recovery_qualified=False,filesystem_replay_qualified=False,
               production_recovery_qualified=False,restored_fileset_only=True,
               authenticated_provenance=False)
SOURCES=("db-control","db-fault","journal-control","journal-fault")
DB="resource.db"
J=DB+"-journal"
CALL=re.compile(r"([a-zA-Z0-9_]+)\((.*)\)\s+= (.*)")
FD=re.compile(r"(\d+)<([^<>]+)>")
FIRST=re.compile(r"(close|write|writev|pwrite64|pwritev|pwritev2|fsync|fdatasync|ftruncate|fcntl|dup|dup2|dup3|pread64|read)\((\d+)(?=[<,)])")
CWD=r"AT_FDCWD(?:</[A-Za-z0-9_./-]*>)?"
META={"access","faccessat","faccessat2","stat","lstat","statx","newfstatat","fstatat64",
      "fstat","readlink","readlinkat","getcwd"}
LOCKS={"F_GETFD","F_SETFD","F_GETFL","F_GETLK","F_SETLK","F_SETLKW","F_GETLK64","F_SETLK64","F_SETLKW64"}


def digest(data):
    return sha256(data).hexdigest()


def journal_records(data,before):
    need(len(before)==9*B and before[:16]==b"SQLite format 3\0" and before[16:18]==b"\x10\x00",
         "database geometry")
    need(len(data)==SECTOR+6*RECORD and data[:12]==MAGIC+b"\0\0\0\x06","journal header/size")
    nonce,pages,sector,page=struct.unpack_from(">IIII",data,12)
    need((pages,sector,page)==(9,SECTOR,B) and data[28:SECTOR]==bytes(SECTOR-28),"journal geometry")
    nums=[]
    for i in range(6):
        off=SECTOR+i*RECORD
        num=struct.unpack_from(">I",data,off)[0]
        original=data[off+4:off+4+B]
        check=struct.unpack_from(">I",data,off+4+B)[0]
        need(1<=num<=9 and num not in nums and original==before[(num-1)*B:num*B]
             and check==checksum(nonce,original),"journal page/checksum")
        nums.append(num)
    need(nums==[2,9,8,7,6,1],"locked journal record order")
    return nums


def extract(source,image,expected,armed,final_map=None):
    need(source in SOURCES,"source label")
    files,maps=Image(image).files()
    hot=source=="db-fault"
    need(set(files)==({DB,J} if hot else {DB}) and files[DB]==expected,"source namespace/DB bytes")
    if source.startswith("db-"):
        need(maps[DB][0]*B==armed["target"],"DB selected physical block")
    else:
        need(final_map is not None and [x*B for x in maps[DB]]==db_offsets(final_map,len(expected))
             and armed["target"] not in [x*B for x in maps[DB]],"journal fault DB extent binding")
    records=journal_records(files[J],expected) if hot else []
    origin=dict(source=source,image_sha256=digest(image),uuid=armed["uuid"],
                files={k:dict(sha256=digest(v),size=len(v),blocks=maps[k]) for k,v in sorted(files.items())},
                journal_records=records)
    return files,origin


def admission(pinned,origin,files):
    """Trusted in-process provenance; no cryptographic authentication claim."""
    need(canonical(pinned)==canonical(origin),"source provenance differs")
    need(set(files)==set(pinned["files"]) and all(
         type(v) is bytes and len(v)==pinned["files"][k]["size"] and
         digest(v)==pinned["files"][k]["sha256"] for k,v in files.items()),"file-set bytes differ")


def reject(pinned,origin,files):
    try:
        admission(pinned,origin,files)
    except AssertionError:
        return
    raise AssertionError("invalid file-set admitted")


def negative_cases(origin,files):
    label=origin["source"]
    wrong=dict(origin,source="journal-fault" if label!="journal-fault" else "db-fault")
    invalid=[("wrong-source",wrong,files),("extra-file",origin,dict(files,unexpected=b"x")),
             ("missing-db",origin,{k:v for k,v in files.items() if k!=DB}),
             ("altered-db",origin,dict(files,**{DB:bytes([files[DB][0]^1])+files[DB][1:]}))]
    if J in files:
        invalid.extend((("missing-journal",origin,{DB:files[DB]}),
                        ("altered-journal",origin,dict(files,**{J:files[J][:-1]+bytes([files[J][-1]^1])}))))
    for _,candidate,payload in invalid:
        reject(origin,candidate,payload)
    return [name for name,_,_ in invalid]


def cross_source_negatives(hot_origin,hot,control_origin,control,cold_origin,cold):
    need(hot_origin["source"]=="db-fault" and control_origin["source"]=="db-control" and
         cold_origin["source"]=="journal-fault" and hot[DB]!=control[DB] and hot[DB]==cold[DB],
         "cross-source controls population")
    # Real mixed bytes, real different image origin, and byte-identical
    # DB from a different source (origin metadata, not content, distinguishes it).
    reject(hot_origin,hot_origin,{DB:control[DB],J:hot[J]})
    reject(hot_origin,control_origin,hot)
    reject(hot_origin,cold_origin,{DB:cold[DB],J:hot[J]})
    return ["committed-db-with-fault-journal","different-control-origin","same-db-different-fault-origin"]


def command(binding):
    need(binding in ("exact","changed"),"binding")
    arg=dict(COMMAND["arg"])
    if binding=="changed":
        arg["owner"]="B"
    return dict(mode="reconcile",arg=arg)


def expected_reply(source,probe,binding):
    need(source in SOURCES and probe in ("ro","recovered") and
         (probe!="recovered" or source=="db-fault"),"probe identity")
    if source=="db-fault" and probe=="ro":
        return dict(status="UNKNOWN",sqlite_error="SQLITE_READONLY_ROLLBACK",error_stage="connect",config=None)
    status=("HISTORICAL_COMMIT" if binding=="exact" else "BINDING_CONFLICT") if source.endswith("-control") else "UNKNOWN"
    return dict(status=status,sqlite_error=None,error_stage=None,config=dict(CONFIG,query_only=1))


def io_trace(raw,directory,probe,binding,before=None,*,worker_name="run_sqlite_reopen.py"):
    """Single process, exact target descriptor lifetimes, fail closed."""
    need(probe in ("ro","recover","recovered") and binding in ("exact","changed") and
         re.fullmatch(r"/[A-Za-z0-9_./-]+",directory),"trace identity")
    need(worker_name in ("run_sqlite_reopen.py","run_sqlite_remount.py"),"worker name")
    need(len(raw)<=4*1024*1024,"trace cap")
    db=directory+"/"+DB
    journal=directory+"/"+J
    objects={directory:"directory",db:"db",journal:"journal"}
    active={}
    events=[]
    for line in raw.splitlines():
        fc=FIRST.match(line)
        launch=line.startswith(("execve(","execveat("))
        marker=line.startswith("write(1") and "CS_REOPEN:" in line
        if not (launch or marker or directory in line or (fc and fc[2] in active)):
            continue
        m=CALL.fullmatch(line)
        need(m is not None,"incomplete target call: "+line[:160])
        name,args,result=m.groups()
        if launch:
            pattern=(r'"[^"]*/'+re.escape(worker_name)+r'", "--worker", "'+re.escape(db)+
                     r'", "'+probe+r'", "'+binding+r'"\],')
            need(not events and name=="execve" and result=="0" and re.search(pattern,args),"worker exec")
            events.append(["launch",probe,binding])
            continue
        if marker:
            mm=re.fullmatch(r'1(?:<[^>]+>)?, "CS_REOPEN:(entry|returned)\\n", (\d+)',args)
            need(name=="write" and mm is not None and int(mm[2])==len("CS_REOPEN:"+mm[1]+"\n")
                 and result==mm[2],"marker write")
            events.append(["mark",mm[1]])
            continue
        if name in META:
            need(not result.startswith("-1 ") or result.startswith(("-1 ENOENT ","-1 EINVAL ")),
                 "unexpected target metadata error")
            continue
        if name in ("open","openat"):
            p=re.fullmatch((CWD+r', ' if name=="openat" else "")+r'"([^"]+)", (.+)',args)
            fd=FD.fullmatch(result)
            need(p and fd and p[1] in objects and fd[2]==p[1] and fd[1] not in active,"target open")
            kind=objects[p[1]]
            flags=p[2]
            need(not any(x in flags for x in ("O_CREAT","O_TRUNC","O_WRONLY")),"unexpected create/truncate")
            if probe!="recover" or kind=="directory":
                need("O_RDONLY" in flags and "O_RDWR" not in flags,"read-only target open")
            elif kind=="db":
                need("O_RDWR" in flags,"recovery DB open")
            active[fd[1]]=p[1]
            events.append(["open",kind,int(fd[1]),flags])
            continue
        if name in ("unlink","unlinkat"):
            need(result=="0" and ((name=="unlink" and args=='"'+journal+'"') or
                 (name=="unlinkat" and re.fullmatch(CWD+r', "'+re.escape(journal)+r'", 0',args))),
                 "target unlink")
            events.append(["unlink","journal"])
            continue
        fd=FD.match(args)
        need(fd and fd[2] in objects and active.get(fd[1])==fd[2],"target FD lifetime")
        kind=objects[fd[2]]
        number=int(fd[1])
        tail=args[fd.end():]
        if name=="close":
            need(not tail and result=="0","target close")
            del active[fd[1]]
            events.append(["close",kind,number])
        elif name in ("fsync","fdatasync"):
            need(not tail and result=="0","target sync")
            events.append(["sync",kind,number,name])
        elif name=="pwrite64":
            size=re.search(r", (\d+), (\d+)$",tail)
            need(kind=="db" and size and int(size[1])==B and result==size[1] and int(size[2])%B==0,
                 "target page write")
            need(before is not None and len(before)==9*B and int(size[2])+B<=len(before),
                 "rollback page bounds")
            payload=tail[:size.start()]
            need(payload.startswith(', '),"rollback payload framing")
            literal=payload[2:]
            need(literal.endswith("...") and re.fullmatch(r'"(?:\\.|[^"\\])*"',literal[:-3]),
                 "rollback shown payload framing")
            try:
                shown=ast.literal_eval("b"+literal[:-3])
            except (ValueError,SyntaxError) as exc:
                raise AssertionError("rollback trace byte string") from exc
            offset=int(size[2])
            need(len(shown)==256 and shown==before[offset:offset+256],"rollback shown page bytes")
            events.append(["write",kind,number,offset,digest(shown)])
        elif name=="ftruncate":
            need(kind=="db" and tail==", "+str(9*B) and result=="0","target truncate")
            events.append(["truncate",kind,number,9*B])
        elif name=="fcntl":
            lock=re.match(r", (F_[A-Z0-9_]+)(?:,|$)",tail)
            need(lock and lock[1] in LOCKS and not result.startswith("-1 "),"target descriptor control")
        elif name in ("read","pread64"):
            need(re.fullmatch(r"\d+",result),"target read")
        else:
            raise AssertionError("unexpected target syscall: "+line[:160])
    need(not active and events and events[0]==["launch",probe,binding] and
         [e[1] for e in events if e[0]=="mark"]==["entry","returned"] and
         events[1]==["mark","entry"] and events[-1]==["mark","returned"],"trace lifecycle")
    return events


def qualify_trace(events,probe,hot=False):
    opens=[e for e in events if e[:2]==["open","db"]]
    need(len(opens)==1,"one DB open")
    mutations=[(i,e) for i,e in enumerate(events) if e[0] in ("write","sync","truncate","unlink")]
    if probe!="recover":
        need(not mutations,"read-only mutation")
        if hot:
            need(any(e[:2]==["open","journal"] for e in events),"hot journal was not inspected")
        return dict(db_writes=0,db_syncs=0,journal_unlinks=0)
    writes=[i for i,e in mutations if e[:2]==["write","db"]]
    syncs=[i for i,e in mutations if e[:2]==["sync","db"]]
    unlinks=[i for i,e in mutations if e[:2]==["unlink","journal"]]
    need(len(writes)==6 and sorted(events[i][3]//B+1 for i in writes)==[1,2,6,7,8,9] and
         len(syncs)==1 and len(unlinks)==1 and max(writes)<syncs[0]<unlinks[0],"engine rollback order")
    need(all(events[i][2]==opens[0][2] for i in writes+syncs),"engine DB descriptor")
    journal_syncs=[i for i,e in mutations if e[:2]==["sync","journal"]]
    need(len(journal_syncs)==1 and journal_syncs[0]<min(writes),"hot journal sync before replay")
    need(all(e[1]=="db" if e[0] in ("write","truncate") else True for _,e in mutations),"unexpected mutation")
    need(not any(i>unlinks[0] for i,e in mutations if e[0]!="unlink"),"I/O after journal unlink")
    return dict(db_writes=6,db_syncs=1,journal_syncs=1,journal_unlinks=1)
