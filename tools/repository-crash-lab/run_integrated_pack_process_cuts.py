"""Actual leased .NET preparation SIGKILL -> fresh integrated observer."""
import fcntl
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
from private_anchor_io import Identity,inode,open_dir,owned
from lease_lifetime_cases import assert_no_children,contend,fd_observation
from run_anchor_lease_lifetime import run_matrix
from run_integrated_pack_admission import capture
from run_reconciliation_unstable import write_exact,sync_dir
from run_integrated_pack_negatives import traced
from pack_admission_oracle import check_refusal
from pack_negative_oracle import refusal_trace,check_provenance
from pack_fd_lifecycle import prove,events
from pack_observation_oracle import verify,verify_inventory
from pack_lease_trace_oracle import witness
from pack_process_cut_oracle import (MODES,CASES,check_cut,logical_capture,project,
                                    check_worker_inventory,check_held_after_kill)
from pack_native_eio_oracle import no_phase_verifier,output_inventory
from intent_framing import encode_history
from intent_model import Binding,Kind,Record
from anchor_framing import Record as AnchorRecord,encode
from run import ROOT,LAB,DLL,invoke


def worker_inventory(pid,path,state):
    proc=Path(f"/proc/{pid}/fd")
    identities=[state["directory"]["inode"],*(v["inode"] for v in state["members"].values())]
    result={}
    for entry in sorted(proc.iterdir(),key=lambda p:int(p.name)):
        target=None
        try:
            target=os.readlink(entry)
            st=entry.stat()
            ident=list(inode(st))
            row=dict(target=target,inode=ident,mode=st.st_mode,size=st.st_size,nlink=st.st_nlink)
            relevant=ident in identities or target==str(path) or target.startswith(str(path)+"/")
            if relevant:
                row["fdinfo"]=(proc.parent/"fdinfo"/entry.name).read_text(encoding="utf-8")
                require(os.readlink(entry)==target and list(inode(entry.stat()))==ident,
                        "parked fixture descriptor changed during inventory")
            result[entry.name]=row
        except FileNotFoundError:
            require(target is None or (target!=str(path) and not target.startswith(str(path)+"/")),
                    "parked fixture descriptor vanished")
    return result


def kill_preparation(path,pinned,boundary,evidence,mode,raw):
    with owned(open_dir(path)) as lease:
        fcntl.flock(lease,fcntl.LOCK_EX|fcntl.LOCK_NB)
        parent=inode(os.fstat(lease))
        command=["dotnet",str(DLL),"integrated-build-leased",str(pinned),str(path),boundary,str(lease)]
        with (evidence/(mode+"-preparation.stderr")).open("x",encoding="utf-8") as stderr:
            with subprocess.Popen(command,cwd=ROOT,stdout=subprocess.PIPE,stderr=stderr,
                    text=True,encoding="utf-8",start_new_session=True,close_fds=True,pass_fds=(lease,)) as child:
                with owned(os.pidfd_open(child.pid)) as pidfd:
                    q=queue.Queue()
                    thread=threading.Thread(target=lambda:q.put(child.stdout.readline()),daemon=True)
                    thread.start()
                    try:
                        line=q.get(timeout=90)
                        thread.join(timeout=5)
                        require(not thread.is_alive() and child.poll() is None,"preparation not parked")
                        (evidence/(mode+"-preparation.stdout")).write_text(line,encoding="utf-8")
                        marker=json.loads(line)
                        require(marker["pid"]==child.pid and os.getpgid(child.pid)==child.pid and
                                marker["path"]==str(path/NAME),"wrong preparation checkpoint")
                        ci,clo=fd_observation(child.pid,lease,path,evidence,mode+"-preparation-lease")
                        pi,pclo=fd_observation(os.getpid(),lease,path,evidence,mode+"-supervisor-lease")
                        require(tuple(ci)==tuple(pi)==parent and clo and pclo,"shared lease differs")
                        contend(path,evidence,mode+"-pre-kill","blocked")
                        parked=capture(path,None,evidence,mode+"-parked")
                        inventory=worker_inventory(child.pid,path,parked)
                        with (evidence/(mode+"-preparation-fd-inventory.json")).open("x") as stream:
                            json.dump(inventory,stream)
                        prepared_fds=check_worker_inventory(mode.split("-",1)[1],inventory,lease,path,parked)
                        require(inventory[str(lease)]["fdinfo"]==
                                (evidence/(mode+"-preparation-lease-fdinfo.txt")).read_text(),
                                "worker lease inventory differs")
                        signal.pidfd_send_signal(pidfd,signal.SIGKILL)
                        exitcode=child.wait(timeout=30)
                        tail=child.stdout.read()
                        (evidence/(mode+"-preparation-tail.txt")).write_text(tail,encoding="utf-8")
                        hi,hclo=fd_observation(os.getpid(),lease,path,evidence,mode+"-post-kill-supervisor-lease")
                        require(tuple(hi)==parent and hclo and check_held_after_kill(
                                (evidence/(mode+"-supervisor-lease-fdinfo.txt")).read_text(),
                                (evidence/(mode+"-post-kill-supervisor-lease-fdinfo.txt")).read_text(),parent[1]),
                                "supervisor lost lease after kill")
                        contend(path,evidence,mode+"-post-kill-held","blocked")
                        killed=capture(path,None,evidence,mode+"-killed")
                        require(parked==killed,"kill changed observed fixture")
                        actual=(evidence/(mode+"-killed-"+NAME+".bin")).read_bytes() if NAME in killed["members"] else None
                        return marker,exitcode,tail,killed,actual,prepared_fds
                    finally:
                        if child.poll() is None:
                            os.killpg(child.pid,signal.SIGKILL)
                            child.wait(timeout=30)
                        thread.join(timeout=5)


def case(mode,point,device,source,data,anchors,evidence):
    suite,name=mode.split("-",1)
    boundary,_,want=CASES[name]
    pinned=evidence/(suite+"-source.pack")
    if not pinned.exists():
        fixture=invoke(["integrated-fixture",suite,pinned],evidence,suite+"-fixture")
    else:
        fixture=json.loads((evidence/(suite+"-fixture.stdout")).read_text())
    raw=pinned.read_bytes()
    fixture_witness(raw,fixture,suite)
    identity=Identity(bytes.fromhex("cd"*32),bytes.fromhex("ab"*32))
    binding=Binding("01"*32,fixture["pack_id"],sha(raw),len(raw))
    ledger,anchor=encode_history(identity.ledger,(Record(Kind.INTENT,binding),))
    anchor_bytes=encode(AnchorRecord(identity,anchor))
    path=point/mode;path.mkdir(mode=0o700)
    write_exact(path/"anchor.lab",anchor_bytes,True)
    write_exact(path/"intent.lab",ledger,True)
    sync_dir(path);sync_dir(point)
    dev,ino=inode(path.stat())
    require(dev==device.stat().st_rdev,"wrong fixture device")
    initial=capture(path,None,evidence,mode+"-initial")
    marker,exitcode,tail,killed,actual,prepared_fds=kill_preparation(path,pinned,boundary,evidence,mode,raw)
    require(check_cut(name,marker,actual,raw,exitcode,tail)==want,"wrong cut")
    require(killed["directory"]["inode"]==initial["directory"]["inode"] and
            all(killed["members"][n]==initial["members"][n] for n in ("anchor.lab","intent.lab")),
            "preparation changed history")
    require(marker["owned"] is (actual is not None),"ownership marker differs")
    assert_no_children(evidence,mode+"-after-kill")
    contend(path,evidence,mode+"-released","acquired")
    before=logical_capture(killed)
    owner=prepared_fds["owner_inode"]
    require(owner==(before["members"]["pack.lab"]["inode"][1] if actual is not None else 0),
            "parked ownership identity differs from killed artifact")
    label=mode+"-observer"
    command=[sys.executable,"-B",str(LAB/"integrated_pack_observer_prepare.py"),str(path),
             str(evidence),label,str(dev),str(ino),"cd"*32,"ab"*32,
             binding.transaction,binding.pack,binding.digest,str(binding.length),str(owner)]
    code,out,err,original=traced(command,evidence,label,stat_trace=name=="after-create")
    traces=project(original,path)
    after=logical_capture(capture(path,None,evidence,mode+"-after"))
    require(before==after and pinned.read_bytes()==raw,"observer modified fixture")
    emitted=list(evidence.glob(label+"-*.bin"))+list(evidence.glob("snapshot-"+label+"*"))
    row=None
    def load(suffix):
        return json.loads((evidence/(label+suffix)).read_text())
    if name=="after-create":
        roots=[(k,events(v)) for k,v in traces.items() if v and
               '"'+command[2]+'"' in v.splitlines()[0] and "execve(" in v.splitlines()[0]]
        require(len(roots)==1,"missing unique observer trace")
        pid,seq=roots[0]
        locks=[m for _,c in seq if (m:=re.fullmatch(r"flock\((\d+)<"+re.escape(str(path))+r">, LOCK_EX\|LOCK_NB\)\s+= 0",c))]
        require(len(locks)==1,"wrong lease acquisition")
        proof=prove(traces,int(pid),int(locks[0][1]),path,command[2],[],admission="empty")
        check_refusal("empty",code,out,err,emitted,proof,before["members"]["pack.lab"])
        no_phase_verifier(evidence,label,"first")
        no_phase_verifier(evidence,label,"second")
    elif name=="partial-write":
        require(code==1 and out=="" and err.endswith("ValueError: actual Pack verifier failed\n") and
                not emitted and not list(evidence.glob(label+"-second-*")),"prefix observer refusal differs")
        no_phase_verifier(evidence,label,"second")
        first=label+"-first"
        reader_err=(evidence/(first+".stderr")).read_text()
        require((evidence/(first+".stdout")).read_text()=="" and
                reader_err.splitlines()[0:1]==["System.IO.InvalidDataException: Invalid trailer magic."] and
                "RawPackReader." in reader_err,"wrong actual prefix verifier refusal")
        mark=load("-first-ready.json")
        trace=refusal_trace(traces,path,command[2],mark)
        proof=prove(traces,trace["pid"],trace["lease_fd"],path,command[2],[mark],refusal="process-prefix")
    else:
        require(code==0 and err=="","fresh observer failed")
        row=json.loads(out)
        require(verify(suite+("-intent-absent" if actual is None else "-intent-present"),
                       row,before,after,fixture,raw)==want,"wrong fresh observation")
        require(row["pid"]!=marker["pid"],"observer is not fresh")
        witness(traces,row,path,command[2])
        proof=prove(traces,row["pid"],row["lease_fd"],path,command[2],row["verifiers"])
        for n in before["members"]:
            physical=NAME if n=="pack.lab" else n
            expected=(evidence/(mode+"-killed-"+physical+".bin")).read_bytes()
            require((evidence/(label+"-"+n+".bin")).read_bytes()==expected,"observer image differs")
            for phase in ("first","second"):
                require((evidence/(f"snapshot-{label}-{phase}-{n}.bin")).read_bytes()==expected,
                        "snapshot image differs")
    output_inventory(evidence,label,code!=0,absent=actual is None)
    if actual is None:
        no_phase_verifier(evidence,label,"first")
        no_phase_verifier(evidence,label,"second")
    # Independently reparse archived verifier inventories and provenance
    # using the actual canonical name, not a reopened or renamed object.
    if actual:
        phases=("first",) if name=="partial-write" else ("first","second")
        for phase in phases:
            prefix=label+"-"+phase
            mark=load("-"+phase+"-ready.json")
            inv=load("-"+phase+"-fd-inventory.json")
            require(inv[str(mark["fd"])]==dict(inode=before["members"]["pack.lab"]["inode"],
                    target=str(path/NAME)),"actual preparation descriptor differs")
            projected={k:dict(v,target=str(path/"pack.lab") if v["target"]==str(path/NAME) else v["target"])
                       for k,v in inv.items()}
            def fields(suffix):
                return {l.split(":",1)[0]:l.split(":",1)[1].strip()
                        for l in (evidence/(prefix+suffix)).read_text().splitlines() if ":" in l}
            check_provenance(projected,mark,before,path,fields("-retained-pack-fdinfo.txt"),
                             fields("-pack-fdinfo.txt"),fields("-lease-fdinfo.txt"))
            require((evidence/(prefix+"-release.txt")).read_bytes()==b"verify\n","wrong verifier release")
    (evidence/(label+"-fd-lifecycle.json")).write_text(json.dumps(proof),encoding="utf-8")
    require(not (path/"pack.lab").exists(),"candidate renamed")
    assert_no_children(evidence,mode+"-after-observer")
    final=contend(path,evidence,mode+"-final","acquired")
    return dict(mode=mode,boundary=boundary,marker=marker,killed_exit=exitcode,actual_bytes=None if actual is None else len(actual),
                actual_sha256=None if actual is None else sha(actual),observer=row,returncode=code,verdict=want,
                fd_lifecycle=proof,preparation_fds=prepared_fds,supervisor_lease_held_after_kill=True,
                acknowledged=False,unchanged=True,final_contention=final,authority="NONE",outcome="pass")


if __name__=="__main__":
    run_matrix(MODES,case,evidence_name="repository-integrated-pack-process-cuts-evidence",
               qualification="integrated-pack-process-cuts-only")
