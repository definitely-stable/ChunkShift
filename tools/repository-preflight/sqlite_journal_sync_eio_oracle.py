"""Independent bounded journal-header EIO witness; no candidate imports."""
import ast
import re
import struct
from hashlib import sha256

from sqlite_db_sync_eio_oracle import (
    BLOCK,SIZE,COMMAND,SETUP,PREFIX,CONFIG,canonical,need,extent,tables,prediction,
    trace_events,checkpoint,marks,failed,reply_expected,qualify as qualify_database,
    NONCLAIMS as BASE_NONCLAIMS)

QUALIFICATION="SQLITE_JOURNAL_HEADER_SYNC_EIO_ONLY"
NONCLAIMS=dict(BASE_NONCLAIMS, arbitrary_journal_fault_qualified=False,
               journal_creation_fault_qualified=False, journal_header_sync_only=True,
               preflushed_fixture=True)
MAGIC=bytes.fromhex("d9d505f920a163d7")
SECTOR=512
RECORD=BLOCK+8
PARKED_RECORDS=5
COMMIT_RECORDS=6
HEADER=MAGIC+COMMIT_RECORDS.to_bytes(4,"big")


def db_offsets(raw,size):
    """Independently decode each 4 KiB FIEMAP query, not inferred contiguity."""
    need(type(size) is int and size==9*BLOCK and len(raw)==9*88,"DB map population")
    offsets=[]
    for logical in range(0,size,BLOCK):
        buf=raw[(logical//BLOCK)*88:(logical//BLOCK+1)*88]
        need(struct.unpack_from("<QQIIII",buf)==(logical,BLOCK,0,1,1,0),"DB FIEMAP header")
        start,physical,length,r0,r1,flags,r2,r3,r4=struct.unpack_from("<QQQQQIIII",buf,32)
        need(start%BLOCK==physical%BLOCK==length%BLOCK==0 and length>=BLOCK and
             start<=logical and logical+BLOCK<=start+length and
             0<physical and physical+length<=SIZE and flags in (0,1) and
             not (r0 or r1 or r2 or r3 or r4),"DB allocated extent")
        target=physical+logical-start
        need(0<target and target+BLOCK<SIZE,"DB target bounds")
        offsets.append(target)
    need(len(set(offsets))==9,"overlapping DB blocks")
    return offsets


def extract_db(image,offsets):
    need(len(image)==SIZE and len(offsets)==9 and len(set(offsets))==9 and
         all(type(x) is int and 0<x and x%BLOCK==0 and x+BLOCK<SIZE for x in offsets),
         "physical image/map")
    return b"".join(image[x:x+BLOCK] for x in offsets)


def checksum(nonce,page):
    need(len(page)==BLOCK,"journal page size")
    return (nonce+sum(page[i] for i in range(BLOCK-200,-1,-200))) & 0xffffffff


def parked_records(journal,before):
    need(len(before)==9*BLOCK and before[:16]==b"SQLite format 3\0" and
         before[16:18]==b"\x10\x00","DB geometry")
    need(len(journal)==SECTOR+PARKED_RECORDS*RECORD and journal[:12]==bytes(12),
         "unpublished journal header/extent")
    nonce,pages,sector,page=struct.unpack_from(">IIII",journal,12)
    need((pages,sector,page)==(9,SECTOR,BLOCK) and journal[28:SECTOR]==bytes(SECTOR-28),
         "journal geometry/padding")
    records=[]
    for i in range(PARKED_RECORDS):
        off=SECTOR+i*RECORD
        number=struct.unpack_from(">I",journal,off)[0]
        data=journal[off+4:off+4+BLOCK]
        check=struct.unpack_from(">I",journal,off+4+BLOCK)[0]
        need(2<=number<=9 and number not in records and
             data==before[(number-1)*BLOCK:number*BLOCK] and
             check==checksum(nonce,data),"journal original page/checksum")
        records.append(number)
    return nonce,records


def write_layout(records):
    out=[(SECTOR,0)]
    for i in range(len(records)):
        off=SECTOR+i*RECORD
        out.extend(((4,off),(BLOCK,off+4),(4,off+4+BLOCK)))
    return out


def write_payloads(raw,journal_path):
    """Bind all shown pwrite bytes (strace -s256), never infer hidden bytes."""
    prefix=re.compile(r"pwrite64\((\d+)<"+re.escape(journal_path)+r">, (.*), (\d+), (\d+)\)\s+= (\d+)")
    out=[]
    for line in raw.splitlines():
        m=prefix.fullmatch(line)
        if not m:
            continue
        count=int(m[3])
        truncated=count>256
        shown=m[2]
        need(count==int(m[5]) and shown.endswith("...")==truncated,"journal write truncation/result")
        literal=shown[:-3] if truncated else shown
        need(re.fullmatch(r'"(?:\\.|[^"\\])*"',literal),"journal byte string")
        try:
            data=ast.literal_eval("b"+literal)
        except (ValueError,SyntaxError) as exc:
            raise AssertionError("invalid strace byte string") from exc
        need(type(data) is bytes and len(data)==min(count,256),"journal shown payload size")
        out.append((int(m[1]),int(m[4]),count,data))
    return out


def qualify_journal(raw,parked_raw,directory,mode,journal,before):
    fault=mode=="fault"
    nonce,records=parked_records(journal,before)
    park=trace_events(parked_raw,directory,mode,partial=True)
    checkpoint(park)
    events=trace_events(raw,directory,mode)
    need(raw.startswith(parked_raw) and events[:len(park)]==park,"parked raw/parsed trace prefix")
    need(marks(events)==PREFIX+["released"]+([] if fault else ["after-commit"])+["returned"]
         and events[-1]==["mark","returned"],"transaction lifecycle")
    release=events.index(["mark","released"])
    js=[i for i,e in enumerate(events) if e[:2]==["sync","journal"]]
    need(len(js)>=2 and release<js[0]<js[1],"journal sync population/order")
    first,second=js[:2]
    fd=events[first][2]
    need(events[first][-1]==0 and events[second][2]==fd and
         events[second][-1]==("EIO" if fault else 0),"first/second journal sync result")
    writes=[i for i,e in enumerate(events[:second]) if e[:2]==["write","journal"]]
    pw=[e for e in park if e[:2]==["write","journal"]]
    need([tuple(e[3:5]) for e in pw]==write_layout(records) and
         all(e[2]==fd and e[-1]==e[3] for e in pw),"parked journal write layout")
    all_records=records+[1]
    expected=write_layout(all_records)+[(12,0)]
    need([tuple(events[i][3:5]) for i in writes]==expected and
         all(events[i][2]==fd and events[i][-1]==events[i][3] for i in writes),
         "complete journal write layout")
    need(release<writes[-4]<writes[-3]<writes[-2]<first<writes[-1]<second,
         "sixth record/first sync/header/second sync")
    dirs=[i for i,e in enumerate(events[:second]) if e[:2]==["sync","directory"]]
    need(len(dirs)==1 and first<dirs[0]<writes[-1] and events[dirs[0]][-1]==0,
         "directory sync between journal flush and header")
    need(not any(e[1]=="db" and e[0] in ("write","sync","truncate") for e in events[:second]
                 if len(e)>=2) and
         not any(e[0] in ("unlink","truncate") for e in events[:second]),"early DB mutation/unlink")
    # Truncate the raw trace logically at the second journal sync; later
    # cleanup I/O is retained, not used to manufacture the initial witness.
    boundary_lines=[]
    sync_pattern=re.compile(r"(?:fsync|fdatasync)\("+str(fd)+r"<"+
                            re.escape(directory+"/resource.db-journal")+r">\)")
    seen=0
    for line in raw.splitlines():
        boundary_lines.append(line)
        if sync_pattern.match(line):
            seen+=1
            if seen==2:
                break
    need(seen==2,"raw boundary binding")
    expected_payloads=[(fd,0,SECTOR,journal[:256])]
    for i,num in enumerate(all_records):
        off=SECTOR+i*RECORD
        page=before[(num-1)*BLOCK:num*BLOCK]
        expected_payloads.extend(((fd,off,4,num.to_bytes(4,"big")),
            (fd,off+4,BLOCK,page[:256]),
            (fd,off+4+BLOCK,4,checksum(nonce,page).to_bytes(4,"big"))))
    need(write_payloads("\n".join(boundary_lines),directory+"/resource.db-journal")==
         expected_payloads+[(fd,0,12,HEADER)],"journal shown page/checksum/header payload")
    need(write_payloads(parked_raw,directory+"/resource.db-journal")==expected_payloads[:-3],
         "parked write payloads")
    errors=[i for i,e in enumerate(events) if failed(e)]
    if fault:
        need(errors and errors[0]==second,"first target failure must be second journal sync EIO")
    else:
        qualify_database(events,park,False)
        need(len(js)==2,"positive journal sync count")
        dbwrites=[e for e in events if e[:2]==["write","db"]]
        need(sorted(e[4]//BLOCK+1 for e in dbwrites)==sorted(all_records),
             "positive DB writes bind journal pages")
    return dict(journal_fd=fd,first_sync=events[first][3],second_sync=events[second][3],
                errno="EIO" if fault else None,parked_records=records,commit_records=all_records,
                header_hex=HEADER.hex(),db_writes_before_second_sync=0,
                subsequent_io_errors=len(errors)-int(fault),tail=events[second+1:],
                application_retry=False)


def mount_evidence(visible,effective):
    """Fail before arming on unexpected effective policy (and replay later)."""
    listed=visible.strip().split(",")
    full=effective.splitlines()
    for opts in (listed,full):
        need(opts.count("rw")==1 and not any(x in opts for x in
             ("ro","emergency_ro","shutdown","errors=panic","discard","nobarrier","barrier=0")),
             "unsafe mount options")
        for key,allowed in (("commit","commit=600"),("errors","errors=remount-ro"),
                            ("data","data=ordered")):
            values=[x for x in opts if x==key or x.startswith(key+"=")]
            need(not values or values==[allowed],"conflicting mount option "+key)
    need("commit=600" in listed and all(full.count(x)==1 for x in
         ("barrier","data=ordered","errors=remount-ro","commit=600")),
         "missing effective mount policy")


def physical_witness(image,offsets,target,journal,before,after,fault):
    need(type(target) is int and 0<target and target%BLOCK==0 and target+BLOCK<SIZE
         and target not in offsets,"journal block overlaps DB")
    data=extract_db(image,offsets)
    expected=before if fault else after
    need(expected is not None and data==expected,"full physical database bytes")
    actual=image[target:target+BLOCK]
    expected_page=journal[:BLOCK] if fault else HEADER+journal[12:BLOCK]
    need(actual==expected_page,"physical journal header block")
    return dict(db_sha256=sha256(data).hexdigest(),
                journal_block_sha256=sha256(actual).hexdigest(),
                db_equals_before=data==before,header_written=not fault)
