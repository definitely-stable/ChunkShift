"""Hosted-only positive live sequence, one virgin lease, no recovery."""
import json
import os
from pathlib import Path
import queue
import signal
import subprocess
import sys
import threading
from integrated_crash_oracle import NAME,require,sha,fixture_witness
from private_anchor_io import Identity,LedgerWorker,Session,virgin_lease,inode
from lease_lifetime_cases import fd_observation,contend
from run_integrated_pack_admission import capture
from run_integrated_pack_process_cuts import worker_inventory
from pack_process_cut_oracle import check_worker_inventory,check_held_after_kill
from pack_live_ack_oracle import MODES,STAGES,stage_check,stage_images,idle_worker,check_preparation,verify_history
from intent_framing import encode_history
from intent_model import Binding,Kind,Record
from anchor_framing import Record as AnchorRecord,encode
from run import ROOT,DLL
from pack_live_ack_cut_oracle import MODES as CUT_MODES,cut_state,verify_cut_marker


def main():
    require(os.environ.get("GITHUB_ACTIONS")=="true" and
            os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and os.getuid()!=0,"hosted only")
    root,mode,source,evidence,dev=sys.argv[1:]
    require(mode in MODES or mode in CUT_MODES,"unknown live mode")
    cut=mode.split('-',1)[1] if mode in CUT_MODES else None
    root,source,evidence=map(Path,(root,source,evidence));path=root/mode
    suite=mode.split("-",1)[0];raw=source.read_bytes()
    fixture=json.loads((evidence/(suite+"-fixture.stdout")).read_text())
    fixture_witness(raw,fixture,suite)
    identity=Identity(bytes.fromhex("cd"*32),bytes.fromhex("ab"*32))
    binding=Binding("01"*32,fixture["pack_id"],sha(raw),len(raw))
    records=(Record(Kind.INTENT,binding),Record(Kind.PREPARED,binding))
    ledger=encode_history(identity.ledger,records)[0]
    anchors=[encode(AnchorRecord(identity,encode_history(identity.ledger,records[:n])[1])) for n in range(3)]
    ledger_source=evidence/(mode+"-ledger-source.bin")
    with ledger_source.open("xb") as out:out.write(ledger)
    states={};markers=[];worker_fds=[];lease_receipts=[]
    with virgin_lease(root,mode,int(dev)) as lease:
        directory=list(inode(os.fstat(lease)));require(directory[0]==int(dev),"wrong live device")
        def snap(stage):
            require(stage==STAGES[len(states)],"wrong stage order")
            prefix=mode+"-physical-"+stage
            state=capture(path,None,evidence,prefix)
            expected=stage_images(stage,ledger,anchors,raw)
            images={n:(evidence/(prefix+"-"+n+".bin")).read_bytes() for n in state["members"]}
            stage_check(state,images,expected,directory);states[stage]=state
            return state
        def held(stage,worker=None):
            label=mode+"-"+stage
            ident,clo=fd_observation(os.getpid(),lease,path,evidence,label+"-controller")
            require(ident==directory and clo,"wrong live controller lease")
            text=(evidence/(label+"-controller-fdinfo.txt")).read_text()
            if lease_receipts:
                require(check_held_after_kill(lease_receipts[0],text,directory[1]),"live controller lease changed")
            lease_receipts.append(text)
            if worker is not None:
                require(worker.child.poll() is None,"ledger worker exited")
                inv=worker_inventory(worker.child.pid,path,states[stage])
                with (evidence/(label+"-ledger-inventory.json")).open("x") as out:json.dump(inv,out)
                return idle_worker(inv,lease,path,states[stage])
            return None
        snap("virgin");held("virgin");contend(path,evidence,mode+"-virgin","blocked")
        worker=LedgerWorker(path,ledger_source,ledger,lease)
        session=Session(lease,path,identity,worker)
        try:
            for n,stage in enumerate(("bootstrap","intent")):
                require(session.perform(n)==anchors[n] and session.count==n and not session.stopped,
                        "live ACK not returned")
                snap(stage);held(stage,worker);contend(path,evidence,mode+"-"+stage,"blocked")
            command=["dotnet",str(DLL),"integrated-build-leased",str(source),str(path),"live-ack",str(lease)]
            with (evidence/(mode+"-preparation.stderr")).open("x",encoding="utf-8") as stderr:
                with subprocess.Popen(command,cwd=ROOT,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=stderr,
                      text=True,encoding="utf-8",close_fds=True,pass_fds=(lease,)) as prep:
                    q=queue.Queue()
                    def read_messages():
                        try:
                            for line in prep.stdout:q.put(line)
                        finally:q.put(None)
                    reader=threading.Thread(target=read_messages,daemon=True);reader.start()
                    try:
                        for stage,cut in (("created","after-create"),("prepared-park","prepared")):
                            line=q.get(timeout=90)
                            require(line is not None and prep.poll() is None,"preparation not parked")
                            m=json.loads(line);markers.append(m)
                            require(m["pid"]==prep.pid and m["path"]==str(path/NAME),"wrong live preparation marker")
                            with (evidence/(mode+"-"+stage+"-marker.json")).open("x") as out:out.write(line)
                            state=snap(stage)
                            inv=worker_inventory(prep.pid,path,state)
                            with (evidence/(mode+"-"+stage+"-preparation-inventory.json")).open("x") as out:json.dump(inv,out)
                            w=check_worker_inventory(cut,inv,lease,path,state);worker_fds.append(w)
                            require(held(stage,worker)==w["mount"],"ledger/preparation mount differs")
                            contend(path,evidence,mode+"-"+stage,"blocked")
                            require(session.count==1 and len(worker.receipts)==2 and len(session.history)==2,
                                    "premature Prepared ACK")
                            prep.stdin.write("continue\n");prep.stdin.flush()
                            (evidence/(mode+"-"+stage+"-release.txt")).write_bytes(b"continue\n")
                        line=q.get(timeout=90)
                        require(line is not None,"missing preparation completion")
                        receipt=json.loads(line)
                        require(q.get(timeout=30) is None and prep.wait(timeout=30)==0,"wrong preparation completion tail")
                        with (evidence/(mode+"-preparation.stdout")).open("x") as out:out.write(line)
                        prep_pid=prep.pid
                    finally:
                        if prep.poll() is None:
                            prep.kill();prep.wait(timeout=30)
                        reader.join(timeout=5)
                        require(not reader.is_alive(),"preparation pipe reader survived")
            require((evidence/(mode+"-preparation.stderr")).read_bytes()==b"","preparation stderr")
            owner=check_preparation(markers,receipt,prep_pid,path,states,raw,*worker_fds)
            snap("prepared-return");held("prepared-return",worker)
            require(states["prepared-return"]==states["prepared-park"] and session.count==1,
                    "preparation changed after return")
            contend(path,evidence,mode+"-prepared-return","blocked")
            def park(boundary,parent=None):
                if cut!=boundary:
                    return
                require(worker.child.poll() is None,"ledger worker exited before cut")
                state=capture(path,None,evidence,mode+"-controller-cut")
                cut_state(boundary,state,states,ledger,anchors,raw,directory,
                          {n:(evidence/(mode+"-controller-cut-"+n+".bin")).read_bytes()
                           for n in state["members"]})
                marker=dict(mode=mode,cut=boundary,pid=os.getpid(),ledger_pid=worker.child.pid,
                            preparation_pid=prep_pid,lease_fd=lease,directory_inode=directory,
                            parent_fd=parent,owner_inode=owner,markers=markers,preparation=receipt,
                            preparation_fds=worker_fds,history=list(session.history),
                            receipts=list(worker.receipts),states=states,cut_state=state,
                            count=session.count,stage=session.stage,completed=list(session.completed),
                            stopped=session.stopped,acknowledged=session.count==2,authority="NONE")
                verify_cut_marker(marker,ledger,anchors,raw,path)
                print(json.dumps(marker),flush=True)
                while True:
                    signal.pause()
            park("before-append")
            def hook(stage,parent,count):
                if count==2:
                    if stage=="before-create-temp":
                        park("ledger-ahead",parent)
                    elif stage=="before-ack":
                        park("before-ack",parent)
            if cut is not None:
                session.hook=hook
            require(session.perform(2)==anchors[2] and session.count==2 and not session.stopped,
                    "Prepared ACK not returned")
            snap("ack");held("ack",worker);contend(path,evidence,mode+"-ack","blocked")
            park("after-ack")
            require(cut is None,"requested cut was not reached")
            history=list(session.history);receipts=list(worker.receipts);ledger_pid=worker.child.pid
        finally:
            worker.close()
        # The ledger worker is gone but the controller still owns the lease.
        ident,clo=fd_observation(os.getpid(),lease,path,evidence,mode+"-worker-closed-controller")
        require(ident==directory and clo and check_held_after_kill(lease_receipts[0],
            (evidence/(mode+"-worker-closed-controller-fdinfo.txt")).read_text(),directory[1]),"lease lost after worker close")
        contend(path,evidence,mode+"-worker-closed","blocked")
    contend(path,evidence,mode+"-released","acquired");snap("released")
    verify_history(history,receipts,states,ledger,anchors,ledger_pid)
    require(source.read_bytes()==raw and ledger_source.read_bytes()==ledger,"live fixture changed")
    print(json.dumps(dict(mode=mode,pid=os.getpid(),lease_fd=lease,directory_inode=directory,
               ledger_pid=ledger_pid,preparation_pid=prep_pid,owner_inode=owner,markers=markers,
               preparation=receipt,preparation_fds=worker_fds,history=history,receipts=receipts,
               states=states,acknowledged=True,lease_closed=True,authority="NONE")),flush=True)


if __name__=="__main__":
    main()
