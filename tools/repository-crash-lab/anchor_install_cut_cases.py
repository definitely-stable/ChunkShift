"""Real anchor install process cuts, with inherited worker lease."""
import json
import os
from pathlib import Path
import queue
import re
import signal
import subprocess
import sys
import threading

from integrated_crash_oracle import require
from run import ROOT,LAB
from private_anchor_io import inode,virgin_lease,read_at,open_dir,owned,MAX_BYTES,RECORD_BYTES
from lease_lifetime_cases import assert_no_children,dead,fd_observation,contend,reap
from anchor_install_cut_oracle import target,post_install,verify_marker,verify


def case(mode,point,device,source,data,anchors,evidence):
    count=target(mode)
    post=post_install(mode)
    path=point/mode
    child=controller_fd=worker_fd=worker_pid=reader=None
    with (evidence/(mode+".stderr")).open("x",encoding="utf-8") as stderr:
        try:
            child=subprocess.Popen([sys.executable,"-B",str(LAB/"anchor_install_cut_controller.py"),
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
            verify_marker(marker,mode,data)
            require(marker["controller_pid"]==child.pid and child.poll() is None,"controller marker differs")
            worker_pid=marker["worker_pid"]
            lease=marker["lease_fd"]
            status=Path(f"/proc/{worker_pid}/status").read_text(encoding="utf-8")
            require(re.search(r"^PPid:\s+"+str(child.pid)+r"$",status,re.M) is not None and
                    os.getpgid(worker_pid)==os.getpgid(child.pid)==child.pid,"worker not owned child")
            worker_fd=os.pidfd_open(worker_pid)
            require(not dead(worker_fd,0),"worker not alive")
            ci,_=fd_observation(child.pid,lease,path,evidence,mode+"-controller")
            wi,cloexec=fd_observation(worker_pid,lease,path,evidence,mode+"-worker")
            contention=[contend(path,evidence,mode+"-initial","blocked")]
            signal.pidfd_send_signal(controller_fd,signal.SIGKILL)
            controller_exit=child.wait(timeout=30)
            worker_exit=reap(worker_pid,worker_fd)
            require(child.stdout.read()=="","unexpected post-marker controller output")
            contention.append(contend(path,evidence,mode+"-final","acquired"))
            # Observe only after both exits; never resume or repair the namespace.
            with owned(open_dir(path)) as fd:
                anchor,installed=read_at(fd,"anchor.lab",RECORD_BYTES,missing=True)
                temp,_=read_at(fd,f"anchor-{count}.tmp",RECORD_BYTES,missing=post)
                ledger,_=read_at(fd,"intent.lab",MAX_BYTES)
            require(anchor==(anchors[count] if post else anchors[0] if count else None) and
                    temp==(None if post else anchors[count]) and
                    ledger==data[:192*count],"actual install-boundary images differ")
            if anchor is not None:
                (evidence/(mode+"-anchor.bin")).write_bytes(anchor)
            if temp is not None:
                (evidence/(mode+"-temp.bin")).write_bytes(temp)
            (evidence/(mode+"-ledger.bin")).write_bytes(ledger)
            names=sorted(p.name for p in path.iterdir())
            try:
                with virgin_lease(point,mode,device.stat().st_rdev):
                    raise AssertionError("existing namespace admitted")
            except FileExistsError:
                pass
            row=dict(mode=mode,controller_exit=controller_exit,worker_exit=worker_exit,
                     contention=contention,controller_fd=ci,worker_fd=wi,
                     directory_inode=list(inode(path.stat())),worker_cloexec=cloexec,
                     anchor_count=count if post else 0 if anchor is not None else None,
                     temp_count=None if post else count,
                     ledger_bytes=len(ledger),names=names,acknowledged=False,
                     reallocation_rejected=True,authority="NONE",outcome="pass")
            if post:
                row.update(installed_inode=list(installed),
                           temp_inode_before_install=marker["temp_inode_before_install"],
                           prior_inode=marker["prior_inode"])
            verify(row)
            return row
        finally:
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
            assert_no_children(evidence,mode+"-after")
