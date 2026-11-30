"""Ledger-specific selective block fault evidence; no recovery authority."""
import struct
from integrated_crash_oracle import require, sha
from ext4_read_eio_oracle import BLOCK, SIZE


def extent_zero(buffer):
    require(len(buffer) == 88, "wrong FIEMAP buffer")
    start, length, flags, mapped, count, reserved = struct.unpack_from("<QQIIII", buffer)
    require((start,length,flags,mapped,count,reserved) == (0,BLOCK,0,1,1,0),
            "unexpected FIEMAP request/response")
    logical, physical, extent, r0, r1, eflags, r2, r3, r4 = struct.unpack_from("<QQQQQIIII",buffer,32)
    require(logical == 0 and extent == BLOCK and eflags in (0,1) and
            not (r0 or r1 or r2 or r3 or r4) and physical % BLOCK == 0 and
            0 < physical and physical + BLOCK < SIZE, "unusable single ledger extent")
    return physical


def checkpoint(row, path, pid, prefix):
    require(row == dict(kind="ledger-fsync-checkpoint",pid=pid,path=str(path),
                        state="Running",attempted="VerifyPrefix",completed="OpenExisting",
                        owned=True,observed_bytes=192,prefix_sha256=sha(prefix)),
            "checkpoint evidence differs")


def result(row, fault):
    require(row == dict(kind="ledger-fsync-result",mode="fault" if fault else "control",
                        state="ReconciliationRequired" if fault else "Observed",
                        attempted="FlushFile" if fault else "CloseParent",
                        completed="AppendFrame" if fault else "CloseParent",
                        owned=True,observed_bytes=192 if fault else 384,
                        writer_closed=True,reader_closed=not fault,parent_closed=True,
                        later_stage_completed=not fault,hresult=5 if fault else None,
                        type="IOException" if fault else None,reuse_rejected=fault),
            "worker result differs")


def physical_witness(block, fixture, fault):
    require(len(block) == BLOCK and len(fixture) == 384, "unexpected physical extent")
    require(block[:192] == fixture[:192], "previous physical Intent changed")
    if fault:
        require(block[192:384] != fixture[192:384], "faulted physical Prepared unexpectedly persisted")
    else:
        require(block[:384] == fixture, "positive physical append differs")
    return dict(prefix_equal=True,second_equal=not fault,block_sha256=sha(block))
