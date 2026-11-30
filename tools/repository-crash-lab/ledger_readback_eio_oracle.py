"""Independent readback error witness. A correct physical image is not an ACK."""
import re
from integrated_crash_oracle import require, sha
from ledger_io_oracle import witness as io_witness


def checkpoint(row,path,pid,fixture):
    require(row == dict(kind="ledger-readback-checkpoint",pid=pid,path=str(path),
                        state="Running",attempted="CloseWriter",completed="FlushFile",
                        owned=True,observed_bytes=192,image_sha256=sha(fixture)),
            "readback checkpoint differs")


def result(row,fault):
    require(row == dict(kind="ledger-readback-result",mode="fault" if fault else "control",
                        state="ReconciliationRequired" if fault else "Observed",
                        attempted="VerifyClosedObject" if fault else "CloseParent",
                        completed="CloseWriter" if fault else "CloseParent",
                        owned=True,observed_bytes=192 if fault else 384,
                        writer_closed=True,reader_closed=True,parent_closed=True,
                        later_stage_completed=not fault,hresult=5 if fault else None,
                        type="IOException" if fault else None,reuse_rejected=fault),
            "readback result differs")


def witness(traces,path,fault):
    """Reuse exact 24 open/write/flush/close events, independently bind reads."""
    reads, io = [], []
    target = re.escape(str(path))
    tag = r"(?P<fd>\d+)<" + target + r">"
    stamp = r"(?P<ts>\d+\.\d+) "
    reader_open = re.compile(stamp + r'openat\([^,]+, "' + target +
                             r'", O_RDONLY[^)]*\)\s+= ' + tag)
    close = re.compile(stamp + r"close\(" + tag + r"\)\s+= 0")
    read = re.compile(stamp + r"pread64\(" + tag +
                      r", .*, (?P<count>\d+), (?P<offset>\d+)\)\s+= (?P<ret>0|[1-9]\d*|-1 EIO \(Input/output error\))")
    opens, closes = [], []
    for trace in traces:
        kept = []
        for raw in trace.splitlines():
            line = raw.strip()
            if f"<{path}>" in line and "pread64(" in line:
                m = read.fullmatch(line)
                require(m is not None,"unexpected ledger read syscall")
                reads.append((m["ts"],m["fd"],int(m["count"]),int(m["offset"]),m["ret"]))
            else:
                kept.append(raw)
                m = reader_open.fullmatch(line)
                if m:
                    opens.append((m["ts"],m["fd"]))
                m = close.fullmatch(line)
                if m:
                    closes.append((m["ts"],m["fd"]))
        io.append("\n".join(kept))
    base = io_witness(io,path)
    require(len(opens)==3,"expected three independent reader opens")
    start,fd=max(opens)
    end=min(ts for ts,f in closes if ts>start and f==fd)
    last=[r for r in sorted(reads) if start<r[0]<end]
    require(last and all(r[1]==fd for r in last),"readback fd differs")
    errors=[r for r in reads if r[4].startswith("-")]
    if fault:
        require(last==errors and len(last)==1 and last[0][2:]==(384,0,"-1 EIO (Input/output error)"),
                "missing exact last-read EIO or retry")
    else:
        require(not errors and last[0][2:]==(384,0,"384") and
                all(r[4]=="0" and r[3]==384 for r in last[1:]),"positive readback differs")
    return dict(base,readback_errno=5 if fault else 0,readback_bytes=0 if fault else 384)


def physical(block,fixture):
    require(len(block)==4096 and len(fixture)==384 and block[:384]==fixture,
            "physical ledger differs after read-only fault")
    return dict(exact=True,block_sha256=sha(block))
