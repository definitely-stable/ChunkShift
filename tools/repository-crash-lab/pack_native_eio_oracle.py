"""Fixed P0 selective data-block EIO contract; no syscall injection."""
import re
import struct
from integrated_crash_oracle import require
from ext4_read_eio_oracle import BLOCK,SIZE

TARGETS={"native-header":0,"native-payload":8192,"native-tail":65536}
PREFIX={"native-header":((65810,40),(65746,64)),
        "native-payload":((65810,40),(65746,64),(0,64),(65610,136)),
        "native-tail":()}
REQUEST={"native-header":(0,64),"native-payload":(64,65536),"native-tail":(65810,40)}
SIZES={"anchor.lab":160,"intent.lab":384,"pack.lab":65850}


def geometry_name(label,phase,member,offset):
    require(label in {s+"-"+n for s in ("sha256","blake3") for n in TARGETS} and
            phase in ("prepared","control","fault","active","control-active") and member in SIZES and
            type(offset) is int and 0<=offset<SIZES[member] and offset%BLOCK==0,
            "unknown geometry evidence identity")
    # Supervisor artifacts must never enter the observer output namespace.
    return f"geometry-{label}-{phase}-{member}-{offset}-fiemap.bin"


def no_phase_verifier(evidence,label,phase):
    require(phase in ("first","second"),"invalid phase")
    prefix=label+"-"+phase
    actual=sorted({p.name for p in evidence.glob(prefix+"-*")}|{
        p.name for p in evidence.glob(prefix+".*")})
    require(not actual,"unexpected "+phase+" snapshot: "+str(actual))


def no_second_snapshot(evidence,label):
    no_phase_verifier(evidence,label,"second")


def output_inventory(evidence,label,fault,*,absent=False):
    require(type(fault) is bool and type(absent) is bool,"wrong observation mode")
    members=set(SIZES)-({"pack.lab"} if absent else set())
    # No exclusion list: even an unexpected observer .bin is a failure.
    actual={p.name for p in evidence.glob(label+"-*.bin")}|{p.name for p in evidence.glob("snapshot-"+label+"*")}
    expected=set() if fault else ({label+"-"+n+".bin" for n in members}|
        {f"snapshot-{label}-{phase}-{n}.bin" for phase in ("first","second") for n in members}|
        {f"snapshot-{label}.json"})
    require(actual==expected,"wrong observer output inventory: "+str(sorted(actual^expected)))
    return actual



def extent(buffer,offset):
    require(len(buffer)==88 and offset%BLOCK==0,"wrong FIEMAP extent request")
    require(struct.unpack_from("<QQIIII",buffer)==(offset,BLOCK,0,1,1,0),"wrong FIEMAP header")
    logical,physical,length,r0,r1,flags,r2,r3,r4=struct.unpack_from("<QQQQQIIII",buffer,32)
    require(flags in (0,1) and not any((r0,r1,r2,r3,r4)) and
            logical%BLOCK==physical%BLOCK==length%BLOCK==0 and
            logical<=offset and offset+BLOCK<=logical+length and
            0<physical and physical+length<=SIZE,"unusable FIEMAP extent")
    result=physical+offset-logical
    require(0<result and result+BLOCK<SIZE,"target outside mapping")
    return result


def native_plan(calls,tag,mode):
    """Successful prefix followed by EIO; only known payload partial allowed."""
    require(mode in TARGETS,"unknown native EIO boundary")
    reads=[]
    for call in calls:
        m=re.fullmatch(r"pread64\("+re.escape(tag)+r", (.*), (\d+), (\d+)\)\s+= (\d+|-1 EIO \(Input/output error\))",call)
        require(m is not None,"wrong native positional read")
        count,offset=int(m[2]),int(m[3])
        if m[4].startswith("-1"):
            require(re.fullmatch(r"0x[0-9a-fA-F]+",m[1]) is not None,"EIO returned unexpected buffer")
            returned=-1
        else:
            returned=int(m[4])
            require(0<returned<=count and m[1].startswith('"'),"invalid positive native read")
        reads.append((offset,count,returned))
    prefix=[(o,n,n) for o,n in PREFIX[mode]]
    require(reads[:len(prefix)]==prefix,"wrong successful prefix before EIO")
    remaining=reads[len(prefix):]
    o,n=REQUEST[mode]
    allowed=[[(o,n,-1)]]
    if mode=="native-payload":
        partial=TARGETS[mode]-o
        allowed.append([(o,n,partial),(o+partial,n-partial,-1)])
    require(remaining in allowed,"wrong native EIO request, retry or partial boundary")
    failed=remaining[-1]
    require(failed[0]<TARGETS[mode]+BLOCK and TARGETS[mode]<failed[0]+failed[1],
            "EIO request misses target block")
    return [dict(offset=o,requested=n,returned=v,errno=5 if v<0 else 0) for o,n,v in reads]


def refusal(code,out,err,reader_out,reader_err,emitted):
    require(code==1 and out=="" and reader_out=="" and not emitted and
            err.endswith("ValueError: actual Pack verifier failed\n") and
            "in verify_fd" in err and "in read_pack" in err,"wrong native observer refusal")
    lines=reader_err.splitlines()
    require(bool(lines) and lines[0].startswith("System.IO.IOException: ") and
            "Input/output error" in lines[0] and "RawPackReader." in reader_err and
            "System.IO.InvalidDataException" not in reader_err and
            "AggregateException" not in reader_err,"native EIO not preserved as reader IOException")
