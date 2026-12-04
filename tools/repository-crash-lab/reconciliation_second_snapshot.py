"""Supervisor for live, read-only second-snapshot native EIO."""
import json
import os
from pathlib import Path
import queue
import signal
import stat
import subprocess
import threading

from dm_error_preflight import owned_mapper, run, table
from run_ext4_read_eio import check_mount
from integrated_crash_oracle import require, sha
from private_anchor_io import inode
from lease_lifetime_cases import fd_observation, contend
from run import ROOT
from reconciliation_read_eio_oracle import check_emitted


def switch_live_readonly(point,device,name,token,previous,replacement):
    check_mount(point,device,True)
    require(owned_mapper(name,token)==device,"mapper changed")
    table(name," ".join(previous.split()))
    # Standard filesystem-locking suspend. No --noflush or --nolockfs.
    run("sudo","dmsetup","suspend",name)
    try:
        run("sudo","dmsetup","load",name,"--table",replacement)
    finally:
        run("sudo","dmsetup","resume",name)
    require(owned_mapper(name,token)==device,"mapper changed after resume")
    check_mount(point,device,True)
    return table(name," ".join(replacement.split()))


def check_marker(marker,parent,images,pid,lease_fd):
    require(type(pid) is int and pid>0 and type(lease_fd) is int and lease_fd>2,
            "checkpoint process identity")
    expected=dict(kind="first-snapshot-complete",pid=pid,lease_fd=lease_fd,
                  names=sorted(images),files={n:dict(bytes=len(data),sha256=sha(data),
                  inode=list(inode((parent/n).stat()))) for n,data in images.items()},authority="NONE")
    require(marker==expected,"first snapshot marker differs")


def cache_evidence_name(label,*,retained=False):
    require(type(retained) is bool and type(label) is str and bool(label) and
            Path(label).name==label and label not in (".",".."),"invalid cache evidence identity")
    # Keep historical second-snapshot/instability evidence names unchanged.
    # Retained checkpoints are not completed second snapshots.
    return ("checkpoint-"+label+"-post-transition-cache.json" if retained else
            label+"-second-cache.json")


def parked(args,parent,evidence,label,images,activate,cold,*,transition_key="active_table",after_images=None,
           marker_check=check_marker,emitted_check=check_emitted,held_check=None,
           retained_cache=False,pack_transition=False,post_cache=None):
    require(post_cache is None or (pack_transition and callable(post_cache)),
            "invalid extra cache witness")
    require(type(pack_transition) is bool and (not pack_transition or
            (transition_key=="mutation" and retained_cache and after_images is not None)),
            "invalid Pack transition mode")
    cache_name=cache_evidence_name(label,retained=retained_cache)
    require(transition_key in ("active_table","mutation"),"unknown transition evidence")
    if pack_transition:
        sizes={"anchor.lab":160,"intent.lab":384,"pack.lab":65850}
        require(type(after_images) is dict and set(after_images) in
                ({"anchor.lab","intent.lab"},{"anchor.lab","intent.lab","pack.lab"}) and
                all(type(v) is bytes and len(v)==sizes[n] for n,v in after_images.items()),
                "invalid Pack post-mutation cache targets")
    else:
        require(after_images is None or (transition_key=="mutation" and type(after_images) is dict
                and set(after_images) in ({"anchor.lab"},{"intent.lab"},{"anchor.lab","intent.lab","anchor-1.tmp"})
                and all(type(v) is bytes and 0<len(v)<=384 for v in after_images.values())),
                "invalid post-mutation cache targets")
    # First line is a checkpoint, not a result; keep the two channels
    # separately in the evidence. No observer result before release.
    with subprocess.Popen(args,cwd=ROOT,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE,text=True,encoding="utf-8",
                          start_new_session=True,close_fds=True) as child:
        pipe_stats={"stdin":os.fstat(child.stdin.fileno()),"stdout":os.fstat(child.stdout.fileno())}
        require(all(stat.S_ISFIFO(st.st_mode) for st in pipe_stats.values()),"expected supervisor pipes")
        pipes={n:st.st_ino for n,st in pipe_stats.items()}
        require(pipes["stdin"]!=pipes["stdout"],"aliased supervisor pipes")
        messages=queue.Queue()
        reader=threading.Thread(target=lambda: messages.put(child.stdout.readline()),daemon=True)
        reader.start()
        try:
            line=messages.get(timeout=90)
            reader.join(timeout=5)
            require(not reader.is_alive() and child.poll() is None,"observer not parked")
            (evidence/(label+"-checkpoint.json")).write_text(line,encoding="utf-8")
            marker=json.loads(line)
            pid,lease=marker["pid"],marker["lease_fd"]
            marker_check(marker,parent,images,pid,lease)
            status=Path(f"/proc/{pid}/status").read_text(encoding="utf-8")
            (evidence/(label+"-checkpoint-status.txt")).write_text(status,encoding="utf-8")
            require(os.getpgid(pid)==child.pid and any(s.split()==["TracerPid:",str(child.pid)]
                    for s in status.splitlines()),"checkpoint not owned tracee")
            def pipe_check():
                require(all(os.readlink(f"/proc/{pid}/fd/{fd}")==f"pipe:[{pipes[n]}]"
                            for fd,n in ((0,"stdin"),(1,"stdout"))),"tracee pipe identity differs")
            pipe_check()
            observed,cloexec=fd_observation(pid,lease,parent,evidence,label+"-checkpoint")
            require(observed==list(inode(parent.stat())) and cloexec,"checkpoint lease differs")
            contend(parent,evidence,label+"-checkpoint","blocked")
            emitted_check(evidence,label,True)
            if held_check is not None:
                held_check(marker,"checkpoint")
            active=activate()
            # Evict only after the actual transition; no read of target bytes.
            cache_targets=images if after_images is None else after_images
            cache={n:cold(parent/n,len(data)) for n,data in cache_targets.items()}
            if post_cache is not None:
                require("retained-detached" not in cache,"duplicate detached cache witness")
                cache["retained-detached"]=post_cache(marker)
            with (evidence/cache_name).open("x",encoding="utf-8") as out:
                json.dump(cache,out)
            observed2,cloexec2=fd_observation(pid,lease,parent,evidence,label+"-release")
            require(observed2==observed and cloexec2,"lease changed before release")
            contend(parent,evidence,label+"-release","blocked")
            require(child.poll() is None,"observer exited before release")
            pipe_check()
            emitted_check(evidence,label,True)
            if held_check is not None:
                held_check(marker,"release")
            (evidence/(label+"-release.json")).write_text(json.dumps(dict(
                pid=pid,lease_fd=lease,pipes=pipes,cache=cache,authority="NONE",**{transition_key:active})),encoding="utf-8")
            child.stdin.write("continue\n")
            child.stdin.flush()
            stdout,stderr=child.communicate(timeout=90)
            return child.returncode,stdout,stderr,line,dict(marker=marker,cache=cache,pipes=pipes,**{transition_key:active})
        finally:
            if child.poll() is None:
                os.killpg(child.pid,signal.SIGKILL)
                child.wait(timeout=30)
            reader.join(timeout=5)
