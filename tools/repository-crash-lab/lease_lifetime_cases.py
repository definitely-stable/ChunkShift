"""Linux pidfd/subreaper supervisor. No reopen, resume or repair."""
import ctypes
import fcntl
import json
import os
from pathlib import Path
import queue
import re
import select
import signal
import subprocess
import sys
import threading
import time

from integrated_crash_oracle import require,sha
from run import ROOT,LAB
from private_anchor_io import inode,virgin_lease,read_at,open_dir,owned,MAX_BYTES,RECORD_BYTES
from lease_lifetime_oracle import verify


def enable_subreaper():
    libc=ctypes.CDLL(None,use_errno=True)
    # PR_SET_CHILD_SUBREAPER: adopted worker is waitpid-owned by supervisor.
    if libc.prctl(36,1,0,0,0)!=0:
        error=ctypes.get_errno()
        raise OSError(error,os.strerror(error))


def assert_no_children(evidence,label):
    """Fail closed on ANY unaccounted child, including an exited orphan."""
    try:
        pid,status=os.waitpid(-1,os.WNOHANG)
    except ChildProcessError:
        (evidence/(label+"-children.json")).write_text(
            json.dumps(dict(no_children=True,children=[])),encoding="utf-8")
        return
    # waitpid==0 means a live child; >0 means an unexpected child was reaped.
    # Snapshot all supervisor threads' child lists without signalling anyone.
    children=set()
    for task in Path("/proc/self/task").iterdir():
        try:
            children.update(int(value) for value in (task/"children").read_text(
                encoding="utf-8").split())
        except FileNotFoundError:
            continue
    observations=[]
    for child_pid in sorted(children):
        try:
            status_text=Path(f"/proc/{child_pid}/status").read_text(encoding="utf-8")
            fields={line.split(":",1)[0]:line.split(":",1)[1].strip()
                    for line in status_text.splitlines()
                    if line.startswith(("Name:","State:","PPid:","Tgid:"))}
            observations.append(dict(pid=child_pid,pgid=os.getpgid(child_pid),**fields))
        except (FileNotFoundError,ProcessLookupError):
            observations.append(dict(pid=child_pid,observation="exited during snapshot"))
    report=dict(no_children=False,waitpid=pid,wait_status=status,children=observations)
    (evidence/(label+"-children.json")).write_text(json.dumps(report),encoding="utf-8")
    raise ValueError(f"unexpected adopted child at {label}: {report}")


def assert_only_owned_child(evidence,label,child):
    """One explicitly owned live provider; no other live or exited child.

    This is a separate, bounded composition contract, not an exception by
    process name. No arbitrary PID allowlist, no waitpid(-1) consumption of
    unexpected exit status. The direct Popen child has not been reaped;
    its PID cannot be reused while it remains waitable by this process.
    The observer is sequential here, after the verifier has been joined.
    """
    require(type(child) is subprocess.Popen and type(child.pid) is int and
            child.pid > 0 and child.returncode is None, "invalid owned provider process")
    expected = child.pid
    def children():
        observed=set()
        for task in Path("/proc/self/task").iterdir():
            try:
                observed.update(int(v) for v in (task/"children").read_text(
                    encoding="utf-8").split())
            except FileNotFoundError:
                continue
        return sorted(observed)
    before=children()
    # Observe any exited child without consuming its status, including
    # zombies not visible in an otherwise racing /proc children snapshot.
    exited=os.waitid(os.P_ALL,0,os.WEXITED|os.WNOHANG|os.WNOWAIT)
    try:
        fields={line.split(":",1)[0]:line.split(":",1)[1].strip()
                for line in Path(f"/proc/{expected}/status").read_text(
                    encoding="utf-8").splitlines()
                if line.startswith(("Name:","State:","PPid:","Tgid:"))}
    except FileNotFoundError:
        fields={}
    after=children()
    report=dict(no_children=False,expected_provider=expected,before=before,after=after,
                exited=None if exited is None else exited.si_pid,
                provider=fields,parent=os.getpid())
    with (evidence/(label+"-children.json")).open("x",encoding="utf-8") as out:
        json.dump(report,out,sort_keys=True)
    require(before==after==[expected] and exited is None and
            fields.get("PPid")==str(os.getpid()) and fields.get("Tgid")==str(expected) and
            fields.get("State","").split(" ",1)[0] in ("R","S","D","I"),
            "unexpected child or dead owned provider at "+label)


def dead(fd,timeout=30):
    p=select.poll()
    p.register(fd,select.POLLIN)
    return bool(p.poll(int(timeout*1000)))


def fd_observation(pid,fd,path,evidence,label):
    proc=Path(f"/proc/{pid}/fd")
    st=os.stat(proc/str(fd))
    require(inode(st)==inode(path.stat()),"process descriptor identity differs")
    require(os.readlink(proc/str(fd))==str(path),"descriptor name differs")
    info=Path(f"/proc/{pid}/fdinfo/{fd}").read_text(encoding="utf-8")
    (evidence/(label+"-fdinfo.txt")).write_text(info,encoding="utf-8")
    locks=[line for line in info.splitlines() if line.startswith("lock:")]
    require(len(locks)==1 and re.search(r"\bFLOCK\s+ADVISORY\s+WRITE\b",locks[0]),
            "exclusive flock not observed")
    flags=next(line.split()[1] for line in info.splitlines() if line.startswith("flags:"))
    return list(inode(st)),bool(int(flags,8)&os.O_CLOEXEC)


def contend(path,evidence,label,want):
    # Independent exec, no inherited descriptors.
    r=subprocess.run([sys.executable,"-B",str(LAB/"anchor_capability_probe.py"),"contend",str(path)],
                     capture_output=True,text=True,timeout=30,close_fds=True)
    (evidence/(label+"-contender.json")).write_text(json.dumps(dict(returncode=r.returncode,
                  stdout=r.stdout,stderr=r.stderr)),encoding="utf-8")
    require(r.returncode==(23 if want=="blocked" else 0) and r.stdout==want+"\n" and r.stderr=="",
            "unexpected lock contender")
    return want


def reap(pid,fd):
    require(dead(fd),"process did not terminate")
    observed,status=os.waitpid(pid,0)
    require(observed==pid,"wrong adopted process")
    return os.waitstatus_to_exitcode(status)


def case(mode,point,device,source,data,genesis,evidence):
    path=point/mode
    worker_pid=None
    worker_fd=None
    controller_fd=None
    child=None
    reader=None
    with (evidence/(mode+".stderr")).open("x",encoding="utf-8") as stderr:
        try:
            child=subprocess.Popen([sys.executable,"-B",str(LAB/"lease_lifetime_controller.py"),
                                    str(point),mode,str(source),str(device.stat().st_rdev)],
                                   cwd=ROOT,stdout=subprocess.PIPE,stderr=stderr,text=True,
                                   encoding="utf-8",start_new_session=True,close_fds=True)
            controller_fd=os.pidfd_open(child.pid)
            q=queue.Queue()
            reader=threading.Thread(target=lambda:q.put(child.stdout.readline()),daemon=True)
            reader.start()
            line=q.get(timeout=90)
            reader.join(timeout=5)
            require(not reader.is_alive(),"marker reader still running")
            (evidence/(mode+"-marker.json")).write_text(line,encoding="utf-8")
            marker=json.loads(line)
            require(marker["mode"]==mode and marker["controller_pid"]==child.pid and child.poll() is None,
                    "controller marker differs")
            worker_pid=marker["worker_pid"]
            lease=marker["lease_fd"]
            require(type(worker_pid) is int and worker_pid>0 and worker_pid!=child.pid and
                    type(lease) is int and lease>2,"worker identity")
            status=Path(f"/proc/{worker_pid}/status").read_text(encoding="utf-8")
            require(re.search(r"^PPid:\s+"+str(child.pid)+r"$",status,re.M) is not None and
                    os.getpgid(worker_pid)==os.getpgid(child.pid)==child.pid,"worker not owned child")
            worker_fd=os.pidfd_open(worker_pid)
            require(not dead(worker_fd,0),"worker not alive")
            if mode=="idle-eof":
                require(marker["marker"]==dict(kind="idle-after-genesis",receipt=dict(
                    command="create",pid=worker_pid,count=0,state="Observed",observed_bytes=0,
                    owned=True,writer_closed=True,reader_closed=True,parent_closed=True,sha256=sha(b""))),
                    "idle marker differs")
            else:
                require(marker["marker"]==dict(kind="lease-worker-park",pid=worker_pid,
                                lease_fd=lease,count=1,stage="AppendFrame"),"append marker differs")
            ci,_=fd_observation(child.pid,lease,path,evidence,mode+"-controller")
            wi,cloexec=fd_observation(worker_pid,lease,path,evidence,mode+"-worker")
            contention=[contend(path,evidence,mode+"-initial","blocked")]
            survivor=None
            survivor_inode=None
            if mode=="worker-first":
                signal.pidfd_send_signal(worker_fd,signal.SIGKILL)
                require(dead(worker_fd) and not dead(controller_fd,0),"wrong first death")
                survivor="controller"
                survivor_inode,_=fd_observation(child.pid,lease,path,evidence,mode+"-survivor")
                contention.append(contend(path,evidence,mode+"-surviving","blocked"))
                signal.pidfd_send_signal(controller_fd,signal.SIGKILL)
                controller_exit=child.wait(timeout=30)
                worker_exit=reap(worker_pid,worker_fd)
            else:
                signal.pidfd_send_signal(controller_fd,signal.SIGKILL)
                controller_exit=child.wait(timeout=30)
                if mode=="controller-first":
                    require(not dead(worker_fd,0),"worker exited before survival check")
                    survivor="worker"
                    survivor_inode,_=fd_observation(worker_pid,lease,path,evidence,mode+"-survivor")
                    contention.append(contend(path,evidence,mode+"-surviving","blocked"))
                    signal.pidfd_send_signal(worker_fd,signal.SIGKILL)
                worker_exit=reap(worker_pid,worker_fd)
            require(child.stdout.read()=="","unexpected post-marker controller output")
            contention.append(contend(path,evidence,mode+"-final","acquired"))
            # Fresh read-only observer after both exits; no mutating reopen.
            with owned(open_dir(path)) as fd:
                anchor,_=read_at(fd,"anchor.lab",RECORD_BYTES)
                ledger,_=read_at(fd,"intent.lab",MAX_BYTES)
            require(anchor==genesis and ledger==(b"" if mode=="idle-eof" else data[:192]) and
                    set(p.name for p in path.iterdir())=={"anchor.lab","intent.lab"},"actual post-exit images differ")
            (evidence/(mode+"-anchor.bin")).write_bytes(anchor)
            (evidence/(mode+"-ledger.bin")).write_bytes(ledger)
            try:
                with virgin_lease(point,mode,device.stat().st_rdev):
                    raise AssertionError("existing namespace admitted")
            except FileExistsError:
                pass
            row=dict(mode=mode,controller_pid=child.pid,worker_pid=worker_pid,lease_fd=lease,
                     controller_exit=controller_exit,worker_exit=worker_exit,contention=contention,
                     controller_fd=ci,worker_fd=wi,directory_inode=list(inode(path.stat())),
                     worker_cloexec=cloexec,worker_exclusive_flock=True,controller_exclusive_flock=True,
                     survivor=survivor,survivor_fd=survivor_inode,survivor_exclusive_flock=survivor is not None,
                     ledger_bytes=len(ledger),anchor_count=0,reallocation_rejected=True,authority="NONE",outcome="pass")
            verify(row)
            return row
        finally:
            # Owned process group fallback before controller death, including
            # failures before the marker. Never signal unrelated PIDs.
            if child is not None and child.poll() is None:
                os.killpg(child.pid,signal.SIGKILL)
                child.wait(timeout=30)
            if worker_fd is not None:
                if not dead(worker_fd,0):
                    signal.pidfd_send_signal(worker_fd,signal.SIGKILL)
                try:
                    reap(worker_pid,worker_fd)
                except ChildProcessError:
                    pass
                os.close(worker_fd)
            if controller_fd is not None:
                os.close(controller_fd)
            if reader is not None:
                reader.join(timeout=5)
            # No silent cleanup success for live OR exited unknown children.
            assert_no_children(evidence,mode+"-after")
