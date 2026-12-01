"""Independent process-only crash matrix and read-only diagnostic oracle."""
import os
from pathlib import Path
import stat
import sys
from integrated_crash_oracle import require, sha
from run import ROOT

sys.path.insert(0,str(ROOT/"tools/repository-preflight"))
from intent_model import Binding, Kind, Observation, Record, Verdict
from intent_framing import encode_history, recover_bytes, scan, ScanState

LEDGER_ID=bytes.fromhex("ab"*32)
BINDING=Binding("01"*32,"02"*32,"03"*32,65850)
RECORDS=(Record(Kind.INTENT,BINDING),Record(Kind.PREPARED,BINDING))
CREATE=("OpenParent","CreateExclusive","VerifyPrefix","FlushFile","CloseWriter",
        "VerifyClosedObject","FlushParentDirectory","Observed")
APPEND=("OpenParent","OpenExisting","VerifyPrefix","AppendFrame","FlushFile",
        "CloseWriter","VerifyClosedObject","CloseParent","Observed")
BOUNDARIES=tuple(f"{op}-{stage}" for op,stages in
                 (("create",CREATE),("intent",APPEND),("prepared",APPEND)) for stage in stages)
CASES=BOUNDARIES+("control",)


def fixture():
    # The returned candidate anchor is intentionally discarded.
    return encode_history(LEDGER_ID,RECORDS)[0]


def expected(boundary):
    require(boundary in CASES,"unknown boundary")
    control=boundary=="control"
    op,stage=("prepared","Observed") if control else boundary.split("-",1)
    stages=CREATE if op=="create" else APPEND
    index=stages.index(stage)
    before={"create":0,"intent":0,"prepared":192}[op]
    observed=stage=="Observed"
    size=(None if stage=="OpenParent" else 0) if op=="create" else (
        before+192 if index>=stages.index("AppendFrame") else before)
    parent_stage="FlushParentDirectory" if op=="create" else "CloseParent"
    return dict(kind="ledger-crash-control" if control else "ledger-crash-checkpoint",
                operation=op,stage=stage,boundary=op+"-"+stage,
                state="Observed" if observed else "Running",
                attempted=parent_stage if observed else stage,
                completed=parent_stage if observed else (stages[index-1] if index else "None"),
                owned=op!="create" or index>=CREATE.index("CreateExclusive"),
                observed_bytes=(size if observed else before),
                writer_closed=index>=stages.index("CloseWriter"),
                reader_closed=index>=stages.index("VerifyClosedObject"),
                parent_closed=index>=stages.index(parent_stage)),size


def checkpoint(row,boundary,path,pid,data):
    fields,size=expected(boundary)
    require(row==dict(fields,pid=pid,path=str(path),fixture_sha256=sha(data)),
            "checkpoint/lifecycle differs")
    return size


def observe(path):
    """Bounded read-only open; absent is distinct from a real empty file."""
    try:
        fd=os.open(path,os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW)
    except FileNotFoundError:
        require(path.parent.is_dir() and not path.is_symlink(),"unexpected absent path")
        return None
    try:
        before=os.fstat(fd)
        require(stat.S_ISREG(before.st_mode) and before.st_nlink==1 and
                0<=before.st_size<=384,"unexpected private image extent/type")
        data=b""
        while len(data)<=384:
            chunk=os.read(fd,385-len(data))
            if not chunk:
                break
            data+=chunk
        after=os.fstat(fd)
        require(len(data)==before.st_size==after.st_size and
                (before.st_dev,before.st_ino,before.st_mtime_ns,before.st_ctime_ns)==
                (after.st_dev,after.st_ino,after.st_mtime_ns,after.st_ctime_ns),
                "image changed during observation")
        return data
    finally:
        os.close(fd)


def diagnostic(data):
    if data is None:
        return dict(present=False,bytes=None,sha256=None,scan="ABSENT",
                    records=[],verdict="QUARANTINE",model_cells=0,authority="NONE")
    scanned=scan(data,LEDGER_ID)
    # Even granting a hypothetical exact/owned Pack, absent authority
    # prevents trusted recovery. These are model inputs, NOT actual Packs.
    verdicts=[recover_bytes(data,LEDGER_ID,BINDING,observation,owned=owned)
              for observation in Observation for owned in (False,True)]
    require(all(v is Verdict.QUARANTINE for v in verdicts),"unanchored recovery granted trust")
    return dict(present=True,bytes=len(data),sha256=sha(data),scan=scanned.state.name,
                records=[r.kind.name for r in scanned.records],verdict="QUARANTINE",
                model_cells=len(verdicts),authority="NONE")


def verify_image(data,size,fixture_bytes,row):
    want=None if size is None else fixture_bytes[:size]
    require(data==want,"post-termination byte image differs")
    kinds=[] if size is None else [r.kind.name for r in RECORDS[:size//192]]
    expected_row=dict(present=size is not None,bytes=size,sha256=None if want is None else sha(want),
                      scan="ABSENT" if size is None else "UNANCHORED",records=kinds,
                      verdict="QUARANTINE",model_cells=0 if size is None else 8,authority="NONE")
    require(row==expected_row,"independent scanner result differs")
