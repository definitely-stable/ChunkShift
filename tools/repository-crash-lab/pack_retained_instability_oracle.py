"""Same-inode mutation after successful verifier, before retained reread."""
import re
import ast
from decimal import Decimal
from integrated_crash_oracle import require
from pack_instability_oracle import candidate as existing_candidate,transition as existing_transition,capture_check

CASES=("control","in-place","metadata-only")
MODES=tuple(s+"-"+m for s in ("sha256","blake3") for m in CASES)


def candidate(mode,raw,fixture,suite):
    require(mode in CASES,"unknown retained instability")
    return existing_candidate("control" if mode=="metadata-only" else mode,raw,fixture,suite)


def transition(mode,before,changed,first,second):
    require(mode in CASES,"unknown retained instability")
    if mode!="metadata-only":
        row=existing_transition(mode,before,changed,first,second)
    else:
        capture_check(before,first);capture_check(changed,second)
        require(first==second and before["directory"]==changed["directory"] and
                all(before["members"][n]==changed["members"][n] for n in ("anchor.lab","intent.lab")),
                "metadata-only changed bytes or history")
        old=before["members"]["pack.lab"];new=changed["members"]["pack.lab"]
        require({k:v for k,v in old.items() if k not in ("mtime_ns","ctime_ns")}==
                {k:v for k,v in new.items() if k not in ("mtime_ns","ctime_ns")} and
                new["mtime_ns"]==old["mtime_ns"]-1_000_000_000,
                "wrong metadata-only transition")
        row=dict(mode=mode,byte_equal=True,inode_equal=True,present=True)
    old=before["members"]["pack.lab"];new=changed["members"]["pack.lab"]
    require(old["inode"]==new["inode"] and old["size"]==new["size"] and
            old["nlink"]==new["nlink"]==1 and old["mode"]==new["mode"],
            "retained mutation identity differs")
    stamp_changed=(old["mtime_ns"],old["ctime_ns"])!=(new["mtime_ns"],new["ctime_ns"])
    require(stamp_changed==(mode!="control"),"wrong retained stamp transition")
    return dict(row,stamp_changed=stamp_changed)


def refusal(code,out,err,emitted):
    require(code==1 and out=="" and not emitted and
            err.startswith("Traceback (most recent call last):") and
            err.endswith("ValueError: Pack changed during verification\n") and
            "in read_pack" in err and "actual Pack verifier failed" not in err,
            "wrong retained stamp refusal")


def trace_bytes(root,all_traces,path,proof,before,after):
    """Check actual first verifier header and first retained read prefix.

    strace may abbreviate a 64 KiB buffer; require the full header and
    a matching nonempty captured prefix, never claim full read bytes.
    """
    fd=proof["phases"][0]["fd"]
    tag=re.escape(f"{fd}<{path}/pack.lab>")
    quoted=r'("(?:[^"\\]|\\.)*")'
    def parse(line,pattern):
        m=re.fullmatch(pattern,line)
        if m is None:return None
        try:
            v=ast.literal_eval("b"+m[1])
        except (ValueError,SyntaxError) as exc:
            raise ValueError("invalid retained trace bytes") from exc
        return v
    header_pattern=r'\d+\.\d+\s+pread64\('+tag+r', '+quoted+r', 64, 0\)\s+= 64'
    read_pattern=r'\d+\.\d+\s+read\('+tag+r', '+quoted+r'\.\.\., 65536\)\s+= 65536'
    headers=[]
    for lines in all_traces.values():
        for line in lines.splitlines():
            value=parse(line,header_pattern)
            if value is not None:
                headers.append((Decimal(line.split()[0]),value))
    reads=[]
    for line in root.splitlines():
        value=parse(line,read_pattern)
        if value is not None:
            reads.append((Decimal(line.split()[0]),value))
    require(bool(headers) and bool(reads),"missing verifier header or retained buffer prefix")
    headers.sort(key=lambda entry:entry[0])
    reads.sort(key=lambda entry:entry[0])
    read_time,read_data=reads[0]
    preceding=[(t,v) for t,v in headers if t<read_time]
    # The strict lifecycle separately proves descriptor ownership, read
    # counts and phase order. Exactly one header may precede the first
    # retained read; a later successful phase cannot supply that header.
    require(len(preceding)==1,"wrong first verifier header order")
    header=preceding[0][1]
    require(len(header)==64 and header==before[:64] and
            len(read_data)==4096 and read_data==after[:4096],
            "first verifier or retained buffer prefix differs")
    return dict(header_bytes=len(header),retained_prefix_bytes=len(read_data),
                header_equal=header==read_data[:64])
