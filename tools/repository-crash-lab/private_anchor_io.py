"""Tools-only Linux anchor capability, trusted cooperative namespace.

No reopen/resume, production authority, power-loss or antirollback claim.
Controller and worker share the same directory-inode flock description.
"""
from contextlib import contextmanager
import ctypes
import fcntl
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

from integrated_crash_oracle import require, sha
from run import ROOT, DLL

sys.path.insert(0,str(ROOT/"tools/repository-preflight"))
from anchor_framing import Identity, RECORD_BYTES, decode
from anchor_storage_model import Read, ReadKind, WriteAttempt, Step, plan_bootstrap, plan_advance
from intent_framing import MAX_BYTES, FRAME_BYTES
from intent_model import Effect

DIR_FLAGS=os.O_RDONLY|os.O_DIRECTORY|os.O_CLOEXEC|os.O_NOFOLLOW
READ_FLAGS=os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW|os.O_NONBLOCK
CREATE_FLAGS=os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_CLOEXEC|os.O_NOFOLLOW
CURRENT="anchor.lab"
LEDGER="intent.lab"
RENAME_NOREPLACE=1


@contextmanager
def owned(fd):
    # A failed close is ambiguous. Never retry it; preserve primary failure.
    try:
        yield fd
    except BaseException as primary:
        try:
            os.close(fd)
        except BaseException as cleanup:
            raise BaseExceptionGroup("operation and close failed",[primary,cleanup])
        raise
    else:
        os.close(fd)


def inode(info):
    return info.st_dev,info.st_ino


def open_dir(path,*,dir_fd=None):
    return os.open(path,DIR_FLAGS,dir_fd=dir_fd)


def read_at(parent,name,limit,*,missing=False):
    try:
        fd=os.open(name,READ_FLAGS,dir_fd=parent)
    except FileNotFoundError:
        if missing:
            return None,None
        raise
    with owned(fd):
        before=os.fstat(fd)
        require(stat.S_ISREG(before.st_mode) and before.st_nlink==1 and
                before.st_dev==os.fstat(parent).st_dev and 0<=before.st_size<=limit,
                "unexpected file type, link, mount or extent")
        data=bytearray()
        while len(data)<=limit:
            chunk=os.read(fd,limit+1-len(data))
            if not chunk:
                break
            data.extend(chunk)
        after=os.fstat(fd)
        require(len(data)==before.st_size==after.st_size and inode(before)==inode(after) and
                before.st_mtime_ns==after.st_mtime_ns and before.st_ctime_ns==after.st_ctime_ns and
                after.st_nlink==1,"changed or oversized file")
        return bytes(data),inode(after)


def observation(data):
    return Read(ReadKind.MISSING) if data is None else Read(ReadKind.BYTES,data)


def install(parent,temp,*,bootstrap):
    # Exclusive genesis must use renameat2 NOREPLACE, with no fallback.
    # Ordinary replacement explicitly uses renameat: glibc may implement
    # renameat2(flags=0) using renameat, so do not equate API and syscall.
    if not bootstrap:
        os.rename(temp,CURRENT,src_dir_fd=parent,dst_dir_fd=parent)
        return
    libc=ctypes.CDLL(None,use_errno=True)
    rename=libc.renameat2
    rename.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint]
    rename.restype=ctypes.c_int
    if rename(parent,os.fsencode(temp),parent,os.fsencode(CURRENT),RENAME_NOREPLACE)!=0:
        error=ctypes.get_errno()
        raise OSError(error,os.strerror(error))


class LedgerWorker:
    def __init__(self,parent,source,fixture,lease,*,park_callback=None):
        self.fixture=fixture
        self.next=0
        self.receipts=[]
        self.lease=lease
        self.park_callback=park_callback
        require(inode(os.fstat(lease))==inode(os.stat(parent)),"lease path differs")
        self.child=subprocess.Popen(["dotnet",str(DLL),"anchor-ledger-worker",str(source),str(parent),str(lease)],
                                    cwd=ROOT,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                    text=True,encoding="utf-8",close_fds=True,pass_fds=(lease,))

    def perform(self,count):
        require(count==self.next and self.child.poll() is None,"worker not live")
        park=count==1 and self.park_callback is not None
        command="append-1-park" if park else "create" if count==0 else f"append-{count}"
        self.child.stdin.write(command+"\n")
        self.child.stdin.flush()
        row=json.loads(self.child.stdout.readline())
        if park:
            require(row==dict(kind="lease-worker-park",pid=self.child.pid,lease_fd=self.lease,
                              count=1,stage="AppendFrame"),"worker park marker differs")
            self.park_callback(row)
            raise ValueError("park callback returned")
        require(row==dict(command=command,pid=self.child.pid,count=count,state="Observed",
                          observed_bytes=count*FRAME_BYTES,owned=True,writer_closed=True,
                          reader_closed=True,parent_closed=True,
                          sha256=sha(self.fixture[:count*FRAME_BYTES])),"live ledger receipt differs")
        self.receipts.append(row)
        self.next+=1

    def close(self):
        try:
            require(self.child.poll() is None,"worker exited early")
            tail,_=self.child.communicate("quit\n",timeout=30)
            require(self.child.returncode==0 and tail=="","worker close differs")
        finally:
            if self.child.poll() is None:
                self.child.kill()
                self.child.wait(timeout=30)


class Session:
    """One virgin namespace, one lease, no generic reopen/bootstrap on missing."""
    def __init__(self,lease,path,identity,worker,hook=None):
        self.lease=lease
        self.path=path
        self.identity=identity
        self.worker=worker
        self.hook=hook
        self.current=None
        self.current_inode=None
        self.prefix=b""
        self.count=-1
        self.stopped=False
        self.stage="None"
        self.completed=[]
        self.history=[]

    def _begin(self,count):
        require(not self.stopped and count==self.count+1,"session not live")
        self.stopped=True
        self.stage="ADMISSION"
        self.completed=[]

    def _check_current(self,parent):
        data,identity=read_at(parent,CURRENT,RECORD_BYTES,missing=True)
        require(data==self.current and identity==self.current_inode,"current anchor changed")
        return observation(data)

    def perform(self,count):
        self._begin(count)
        before=self.prefix
        after=self.worker.fixture[:count*FRAME_BYTES]
        current=self._check_current(self.lease)
        if count==0:
            require(read_at(self.lease,LEDGER,MAX_BYTES,missing=True)==(None,None),
                    "virgin ledger already exists")
        else:
            require(read_at(self.lease,LEDGER,MAX_BYTES)[0]==before,"prior ledger changed")
        self.stage="LEDGER"
        self.worker.perform(count)
        require(read_at(self.lease,LEDGER,MAX_BYTES)[0]==after,"live ledger bytes differ")
        plan=(plan_bootstrap(self.identity,current,after,virgin_allocation=True,ledger_create_ack=True)
              if count==0 else plan_advance(self.identity,current,before,after,ledger_append_ack=True))
        attempt=WriteAttempt(plan,exclusive_writer=True)
        temp=f"anchor-{count}.tmp"

        def begin(step):
            self.stage=step.name
            require(attempt.next_step is step,"model/native step mismatch")

        def done(step,evidence=None):
            attempt.step(step,Effect.ACK,evidence=evidence)
            self.completed.append(step.name)

        begin(Step.OPEN_PARENT)
        with owned(open_dir(".",dir_fd=self.lease)) as parent:
            require(inode(os.fstat(parent))==inode(os.fstat(self.lease)),"parent changed")
            done(Step.OPEN_PARENT)
            begin(Step.CHECK_CURRENT)
            done(Step.CHECK_CURRENT,self._check_current(parent))
            begin(Step.CREATE_TEMP)
            if self.hook is not None:
                self.hook("before-create-temp",parent,count)
            with owned(os.open(temp,CREATE_FLAGS,0o600,dir_fd=parent)) as writer:
                info=os.fstat(writer)
                require(stat.S_ISREG(info.st_mode) and info.st_nlink==1 and
                        info.st_dev==os.fstat(parent).st_dev,"temporary file admission")
                temp_inode=inode(info)
                done(Step.CREATE_TEMP)
                begin(Step.WRITE_TEMP)
                require(os.write(writer,plan.proposed)==RECORD_BYTES,"short anchor write")
                done(Step.WRITE_TEMP)
                begin(Step.FLUSH_TEMP)
                os.fsync(writer)
                done(Step.FLUSH_TEMP)
                begin(Step.CLOSE_TEMP)
            done(Step.CLOSE_TEMP)
            begin(Step.VERIFY_TEMP)
            data,seen=read_at(parent,temp,RECORD_BYTES)
            require(seen==temp_inode,"temporary inode changed")
            done(Step.VERIFY_TEMP,data)
            begin(Step.RECHECK_CURRENT)
            if self.hook is not None:
                self.hook("before-recheck",parent,count)
            done(Step.RECHECK_CURRENT,self._check_current(parent))
            step=Step.INSTALL_EXCLUSIVE if count==0 else Step.REPLACE_CURRENT
            begin(step)
            if self.hook is not None:
                self.hook("before-install",parent,count)
            install(parent,temp,bootstrap=count==0)
            done(step)
            begin(Step.FLUSH_PARENT)
            if self.hook is not None:
                self.hook("before-parent-flush",parent,count)
            os.fsync(parent)
            done(Step.FLUSH_PARENT)
            begin(Step.VERIFY_CURRENT)
            data,seen=read_at(parent,CURRENT,RECORD_BYTES)
            require(seen==temp_inode and read_at(parent,temp,RECORD_BYTES,missing=True)==(None,None),
                    "installed inode or temporary name differs")
            done(Step.VERIFY_CURRENT,observation(data))
            begin(Step.VERIFY_LEDGER)
            done(Step.VERIFY_LEDGER,read_at(parent,LEDGER,MAX_BYTES)[0])
            begin(Step.CLOSE_PARENT)
        done(Step.CLOSE_PARENT)
        begin(Step.RETURN_ACK)
        if self.hook is not None:
            require(not attempt.acknowledged,"premature model ACK")
            # The operation parent handle has been closed. Never expose a
            # stale descriptor at this boundary; the writer lease remains.
            self.hook("before-ack",None,count)
        done(Step.RETURN_ACK)
        require(attempt.acknowledged,"missing model ACK")
        self.current=plan.proposed
        self.current_inode=temp_inode
        self.prefix=after
        self.count=count
        self.history.append(dict(count=count,steps=list(self.completed),
                                 sha256=sha(plan.proposed),inode=list(temp_inode)))
        self.stopped=False
        return plan.proposed


@contextmanager
def virgin_lease(root,name,device):
    # Existing namespace is never accepted, even when anchor is absent.
    # Trusted stable root and cooperative participants are preconditions.
    with owned(open_dir(root)) as outer:
        require(os.fstat(outer).st_dev==device,"wrong private mount")
        os.mkdir(name,0o700,dir_fd=outer)
        os.fsync(outer)
        with owned(open_dir(name,dir_fd=outer)) as lease:
            require(os.fstat(lease).st_dev==device,"wrong namespace device")
            fcntl.flock(lease,fcntl.LOCK_EX|fcntl.LOCK_NB)
            yield lease
            # No LOCK_UN: the lock survives until the final shared reference closes.
    # Outer handle is also closed exactly once, including on failure.
