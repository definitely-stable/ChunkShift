"""Real pidfd SIGKILL of the live ACK controller, hosted-only."""
import json
import os
from pathlib import Path
import queue
import re
import signal
import subprocess
import sys
import threading
from integrated_crash_oracle import NAME,require,sha,fixture_witness
from private_anchor_io import Identity,owned,virgin_lease
from contextlib import ExitStack
from lease_lifetime_cases import assert_no_children,contend,dead,reap,fd_observation
from run_anchor_lease_lifetime import run_matrix
from run_integrated_pack_admission import capture
from run_integrated_pack_process_cuts import worker_inventory
from pack_live_ack_oracle import stage_check,stage_images,idle_worker
from pack_live_ack_cut_oracle import MODES,verify_cut_marker,cut_state,check_controller_inventory
from run_integrated_pack_live_ack import fresh_observer
from intent_framing import encode_history
from intent_model import Binding,Kind,Record
from anchor_framing import Record as AnchorRecord,encode
from run import ROOT,LAB,invoke


def kill_controller(mode,path,pinned,device,evidence,ledger,anchors,raw):
    child=None;worker_pid=None;worker_fd=None;worker_reaped=False;reader=None
    with ExitStack() as descriptors, (evidence/(mode+"-controller.stderr")).open("x",encoding="utf-8") as stderr:
        try:
            child=subprocess.Popen([sys.executable,"-B",str(LAB/"integrated_pack_live_ack_controller.py"),
                  str(path.parent),mode,str(pinned),str(evidence),str(device.stat().st_rdev)],cwd=ROOT,
                  stdout=subprocess.PIPE,stderr=stderr,text=True,encoding="utf-8",
                  start_new_session=True,close_fds=True)
            with owned(os.pidfd_open(child.pid)) as controller_fd:
                q=queue.Queue();reader=threading.Thread(target=lambda:q.put(child.stdout.readline()),daemon=True)
                reader.start();line=q.get(timeout=150);reader.join(timeout=5)
                require(not reader.is_alive() and bool(line) and child.poll() is None,
                        "controller not parked: "+(evidence/(mode+"-controller.stderr")).read_text()[-4000:])
                marker=json.loads(line)
                (evidence/(mode+"-cut-marker.json")).write_text(line,encoding="utf-8")
                require(marker["pid"]==child.pid and marker["mode"]==mode and
                        marker["cut"]==mode.split("-",1)[1],"wrong cut controller")
                worker_pid=marker["ledger_pid"]
                status=Path(f"/proc/{worker_pid}/status").read_text()
                require(re.search(r"^PPid:\s+"+str(child.pid)+r"$",status,re.M) and
                        os.getpgid(worker_pid)==os.getpgid(child.pid)==child.pid,"unowned ledger worker")
                candidate_fd=descriptors.enter_context(owned(os.pidfd_open(worker_pid)))
                require(not dead(candidate_fd,0) and re.search(r"^PPid:\s+"+str(child.pid)+r"$",
                        Path(f"/proc/{worker_pid}/status").read_text(),re.M) and
                        os.getpgid(worker_pid)==child.pid,"ledger worker not live or owned")
                worker_fd=candidate_fd
                verified=verify_cut_marker(marker,ledger,anchors,raw,path)
                prefix=mode+"-supervisor-parked"
                parked=capture(path,None,evidence,prefix)
                require(parked==marker["cut_state"],"supervisor cut differs")
                cut_state(marker["cut"],parked,marker["states"],ledger,anchors,raw,marker["directory_inode"],
                          {n:(evidence/(prefix+"-"+n+".bin")).read_bytes() for n in parked["members"]})
                for stage,state in marker["states"].items():
                    p=mode+"-physical-"+stage
                    require(json.loads((evidence/(p+".json")).read_text())==state,"historical state differs")
                    stage_check(state,{n:(evidence/(p+"-"+n+".bin")).read_bytes() for n in state["members"]},
                                stage_images(stage,ledger,anchors,raw),marker["directory_inode"])
                ci=worker_inventory(child.pid,path,parked);wi=worker_inventory(worker_pid,path,parked)
                for name,inv in (("controller",ci),("ledger",wi)):
                    with (evidence/(mode+"-parked-"+name+"-inventory.json")).open("x") as out:json.dump(inv,out)
                require(check_controller_inventory(marker,ci,path,parked)==
                        idle_worker(wi,marker["lease_fd"],path,parked),"cut mounts differ")
                for pid,name in ((child.pid,"controller"),(worker_pid,"ledger")):
                    ident,clo=fd_observation(pid,marker["lease_fd"],path,evidence,mode+"-cut-"+name)
                    require(ident==marker["directory_inode"] and clo,"cut lease identity differs")
                contend(path,evidence,mode+"-cut-held","blocked")
                signal.pidfd_send_signal(controller_fd,signal.SIGKILL)
                code=child.wait(timeout=30)
                worker_exit=reap(worker_pid,worker_fd);worker_reaped=True
                require(code==-signal.SIGKILL and worker_exit==0 and child.stdout.read()=="",
                        "wrong killed controller or ledger EOF exit")
                contend(path,evidence,mode+"-cut-released","acquired")
                killed=capture(path,None,evidence,mode+"-killed")
                require(killed==parked and all((evidence/(mode+"-killed-"+n+".bin")).read_bytes()==
                        (evidence/(prefix+"-"+n+".bin")).read_bytes() for n in parked["members"]),
                        "cut state changed after process death")
                assert_no_children(evidence,mode+"-after-kill")
                return marker,verified,killed,code,worker_exit
        finally:
            # Owned session only; normal success never sends a group signal.
            if child is not None and child.poll() is None:
                os.killpg(child.pid,signal.SIGKILL);child.wait(timeout=30)
            if worker_fd is not None and not worker_reaped:
                # The original pidfd is retained; never reopen a numeric PID.
                if not dead(worker_fd,0):
                    signal.pidfd_send_signal(worker_fd,signal.SIGKILL)
                reap(worker_pid,worker_fd)
            if reader is not None:reader.join(timeout=5)


def case(mode,point,device,source,data,anchors,evidence):
    suite,cut=mode.split("-",1);path=point/mode;pinned=evidence/(suite+"-source.pack")
    fixture=(json.loads((evidence/(suite+"-fixture.stdout")).read_text()) if pinned.exists() else
             invoke(["integrated-fixture",suite,pinned],evidence,suite+"-fixture"))
    raw=pinned.read_bytes();fixture_witness(raw,fixture,suite)
    identity=Identity(bytes.fromhex("cd"*32),bytes.fromhex("ab"*32))
    binding=Binding("01"*32,fixture["pack_id"],sha(raw),len(raw))
    records=(Record(Kind.INTENT,binding),Record(Kind.PREPARED,binding))
    ledger=encode_history(identity.ledger,records)[0]
    anchors=[encode(AnchorRecord(identity,encode_history(identity.ledger,records[:n])[1])) for n in range(3)]
    marker,verified,killed,code,worker_exit=kill_controller(mode,path,pinned,device,evidence,ledger,anchors,raw)
    require((evidence/(mode+"-controller.stderr")).read_bytes()==b"","cut controller stderr")
    observed,lifecycle,final=fresh_observer(mode,path,evidence,marker,killed,mode+"-killed",
                                            fixture,raw,binding,cut=cut)
    require(pinned.read_bytes()==raw,"pinned source changed")
    # Existing namespace cannot be reallocated or resumed.
    try:
        with virgin_lease(point,mode,device.stat().st_rdev):
            raise ValueError("existing namespace admitted")
    except FileExistsError:
        pass
    return dict(mode=mode,cut=cut,controller=marker,controller_exit=code,ledger_exit=worker_exit,
                **verified,observer=observed,fd_lifecycle=lifecycle,final_contention=final,
                unchanged=True,reallocation_rejected=True,authority="NONE",outcome="pass")


if __name__=="__main__":
    run_matrix(MODES,case,evidence_name="repository-integrated-pack-live-ack-cuts-evidence",
               qualification="integrated-pack-live-ack-cuts-only")
