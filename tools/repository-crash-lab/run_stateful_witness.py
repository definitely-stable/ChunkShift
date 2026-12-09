#!/usr/bin/env python3
"""Real local subprocess races, SIGKILL cuts, and signed evidence; disposable only."""
import argparse
from collections import Counter
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"repository-preflight"))
from stateful_witness import (Policy, initialize, snapshot, operate, sign_log, cp,
                              decode_request, check_receipt, parse, wire)
from quorum_witness import fingerprint
from transparency_tree import root, consistency
from transparency_verifier import Checkpoint, as_wire

QUALIFICATION="STATEFUL_WITNESS_ADMISSION_ONLY"


def need(ok,message):
    if not ok:
        raise AssertionError(message)


def worker(folder,marker,cut):
    policy=Policy(**parse((folder/"policy.json").read_bytes()))
    raw=sys.stdin.buffer.readline(4098)
    need(raw.endswith(b"\n"),"request framing")
    raw=raw[:-1]
    decode_request(raw)
    (marker/"ready").touch(exist_ok=False)
    need(sys.stdin.buffer.read(1)==b"G","missing release")
    def hook(phase):
        if phase==cut:
            (marker/phase).touch(exist_ok=False)
            need(sys.stdin.buffer.read(1)==b"X","cut not killed")
            raise AssertionError("unexpected cut release")
    result=operate(folder/"state.db",policy,folder/"log.pub",folder/"witness.key",
                   folder/"witness.pub",raw,hook)
    sys.stdout.buffer.write(wire(result)+b"\n")


def wait_marker(proc,path):
    deadline=time.monotonic()+15
    while not path.exists():
        need(proc.poll() is None and time.monotonic()<deadline,"missing marker "+path.name)
        time.sleep(.005)


def keypair(folder,name):
    key,pub=folder/(name+".key"),folder/(name+".pub")
    subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",str(key)],
                   check=True,capture_output=True,timeout=10)
    key.chmod(0o600)
    subprocess.run(["openssl","pkey","-in",str(key),"-pubout","-out",str(pub)],
                   check=True,capture_output=True,timeout=10)


def run(out):
    out.mkdir(parents=True,exist_ok=False)
    counts=Counter()
    fixtures=[]
    with tempfile.TemporaryDirectory() as work,(out/"cases.jsonl").open("xb") as evidence:
        base=Path(work)
        serial=0
        def emit(row):
            evidence.write(wire(dict(row,authority="NONE",ack_status="UNKNOWN",
                                      production_admitted=False))+b"\n")
            evidence.flush()
        for seed in range(2):
            for mode in ("normal","race","cuts","alias"):
                tag=f"{seed}-{mode}"
                folder=base/tag
                folder.mkdir(mode=0o700)
                keypair(folder,"log")
                keypair(folder,"witness")
                scope=sha256(("ChunkShift.StatefulScopeLab.v1:"+tag).encode()).hexdigest()
                policy=Policy(scope,fingerprint(folder/"log.pub"),fingerprint(folder/"witness.pub"))
                (folder/"policy.json").write_bytes(wire(policy.__dict__))
                leaves=tuple(sha256(f"{tag}:{i if seed==0 else i%3}".encode()).digest()
                             for i in range(8))
                fork=list(leaves)
                fork[1]=sha256(("fork:"+tag).encode()).digest()
                fork=tuple(fork)
                def checkpoint(n,history=leaves):
                    return Checkpoint(scope,n,root(scope,history[:n]))
                def signed(c,key="log"):
                    return sign_log(folder/(key+".key"),policy,c)
                initial=signed(checkpoint(1))
                db=folder/"state.db"
                initialize(db,policy,folder/"log.pub",initial)
                genesis=db.read_bytes()
                fixtures.append(dict(seed=seed,mode=mode,policy=policy.__dict__,
                    log_public=(folder/"log.pub").read_text(),
                    witness_public=(folder/"witness.pub").read_text(),
                    leaves=[p.hex() for p in leaves],fork=[p.hex() for p in fork],
                    initial=initial,initial_db_sha256=sha256(genesis).hexdigest()))
                def state():
                    return snapshot(db,policy,folder/"log.pub")
                def request(old=None,new=None,history=leaves,revision=0,envelope=None,path=None):
                    nonlocal serial
                    serial+=1
                    challenge=sha256(f"{tag}:challenge:{serial}".encode()).hexdigest()
                    if old is None:
                        return wire(dict(op="read",challenge=challenge))
                    if path is None:
                        path=consistency(scope,history[:new.size],old.size)
                    return wire(dict(op="admit",challenge=challenge,expected=as_wire(old),
                        revision=revision,candidate=signed(new) if envelope is None else envelope,
                        proof=[p.hex() for p in path]))
                def launch(label,raw,cut="none"):
                    marker=folder/label
                    marker.mkdir()
                    p=subprocess.Popen([sys.executable,"-B",str(Path(__file__).resolve()),
                        "--worker",str(folder),str(marker),cut],stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,stderr=subprocess.PIPE)
                    p.stdin.write(raw+b"\n")
                    p.stdin.flush()
                    return p,marker
                def release(p,marker):
                    wait_marker(p,marker/"ready")
                    p.stdin.write(b"G")
                    p.stdin.flush()
                def collect(p,marker,cut):
                    if cut!="none":
                        wait_marker(p,marker/cut)
                        p.kill()
                    stdout,stderr=p.communicate(timeout=20)
                    need(not stderr,"worker stderr: "+stderr.decode(errors="replace"))
                    if cut!="none":
                        need(p.returncode==-9 and not stdout,"cut returned a receipt")
                        return "killed-"+cut,None
                    need(p.returncode==0 and stdout.endswith(b"\n"),"worker failed")
                    reply=parse(stdout[:-1])
                    return (reply["body"]["status"] if "body" in reply else reply["status"]),reply
                def record(label,raw,p,marker,cut,before,after,status,reply,expected):
                    need(status==expected,"unexpected status "+label+":"+status)
                    if status in ("read","admitted","unchanged"):
                        check_receipt(policy,folder/"witness.pub",raw,reply,after,status)
                    elif reply is not None:
                        need(reply==dict(status=status),"unexpected denial envelope")
                    counts[status]+=1
                    counts["calls"]+=1
                    emit(dict(kind="call",seed=seed,mode=mode,label=label,pid=p.pid,
                        request_hex=raw.hex(),before=before,after=after,reply=reply,
                        exitcode=p.returncode,phase=cut,ready=(marker/"ready").exists(),
                        cut_observed=cut!="none" and (marker/cut).exists(),status=status))
                def call(label,raw,expected,cut="none"):
                    before=state()
                    p,marker=launch(label,raw,cut)
                    try:
                        release(p,marker)
                        status,reply=collect(p,marker,cut)
                    finally:
                        if p.poll() is None:
                            p.kill()
                            p.communicate(timeout=10)
                    after=state()
                    if expected in ("admitted","killed-after-commit"):
                        req=decode_request(raw)
                        need(after==dict(checkpoint=req["candidate"]["body"]["checkpoint"],
                            revision=before["revision"]+1,envelope=req["candidate"]),
                            "wrong committed checkpoint")
                        counts["commits"]+=1
                    else:
                        need(after==before,"unexpected mutation")
                    record(label,raw,p,marker,cut,before,after,status,reply,expected)
                one,three,five=checkpoint(1),checkpoint(3),checkpoint(5)
                if mode=="normal":
                    call("initial-read",request(),"read")
                    call("grow",request(one,three),"admitted")
                    call("equal",request(three,three,revision=1),"unchanged")
                    call("stale",request(one,three),"conflict")
                    # Independent CAS controls: each component must match even
                    # when the other component and the proposed proof are valid.
                    call("wrong-revision-only",request(three,five,revision=0),"conflict")
                    call("wrong-checkpoint-only",request(one,five,revision=1),"conflict")
                    call("rollback-denied",request(three,one,revision=1,path=()),"invalid")
                    call("same-size-fork",request(three,checkpoint(3,fork),revision=1,path=()),"invalid")
                    call("bad-proof",request(three,five,revision=1,path=(bytes(32),)),"invalid")
                    call("wrong-key",request(three,five,revision=1,envelope=signed(five,"witness")),"auth-denied")
                    for field,value in (("size",6),("root","00"*32)):
                        changed=signed(five)
                        changed["body"]["checkpoint"][field]=value
                        call("tamper-"+field,request(three,five,revision=1,envelope=changed),"auth-denied")
                    foreign=replace(five,scope="ab"*32)
                    call("foreign-scope",request(three,five,revision=1,envelope=signed(foreign)),"auth-denied")
                    call("final-read",request(),"read")
                elif mode=="race":
                    before=state()
                    a=request(one,three)
                    b=request(one,checkpoint(3,fork),history=fork)
                    procs=[]
                    try:
                        for label,raw in (("race-a",a),("race-b",b)):
                            p,marker=launch(label,raw)
                            procs.append((label,raw,p,marker))
                        for _,_,p,marker in procs:
                            wait_marker(p,marker/"ready")
                        for _,_,p,marker in procs:
                            release(p,marker)
                        results=[collect(p,marker,"none") for _,_,p,marker in procs]
                    finally:
                        for _,_,p,_ in procs:
                            if p.poll() is None:
                                p.kill()
                                p.communicate(timeout=10)
                    after=state()
                    need(sorted(x[0] for x in results)==["admitted","conflict"] and
                         procs[0][2].pid!=procs[1][2].pid,"race not serialized")
                    for (label,raw,p,marker),(status,reply) in zip(procs,results):
                        if status=="admitted":
                            candidate=decode_request(raw)["candidate"]
                            need(after==dict(checkpoint=candidate["body"]["checkpoint"],
                                revision=1,envelope=candidate),"race winner differs")
                        record(label,raw,p,marker,"none",before,after,status,reply,status)
                    counts["races"]+=1
                    counts["commits"]+=1
                    emit(dict(kind="race",seed=seed,mode=mode,ready_before_release=True,
                              pids=[p.pid for _,_,p,_ in procs],winner=after))
                    call("race-read",request(),"read")
                elif mode=="cuts":
                    call("before",request(one,three),"killed-before-commit","before-commit")
                    call("read-old",request(),"read")
                    lost=request(one,three)
                    call("after",lost,"killed-after-commit","after-commit")
                    call("read-new",request(),"read")
                    call("exact-replay",lost,"conflict")
                    call("reconcile-equal",request(three,three,revision=1),"unchanged")
                    before=state()
                    old_bytes=db.read_bytes()
                    need(not (folder/"state.db-journal").exists(),"active rollback journal")
                    replacement=folder/"replacement"
                    with replacement.open("xb") as f:
                        f.write(genesis)
                        f.flush()
                        os.fsync(f.fileno())
                    os.replace(replacement,db)
                    fd=os.open(folder,os.O_RDONLY|os.O_DIRECTORY)
                    try:
                        os.fsync(fd)
                    finally:
                        os.close(fd)
                    after=state()
                    need(after["revision"]==0 and after["checkpoint"]==as_wire(one) and
                         db.read_bytes()==genesis,"rollback control differs")
                    counts["rollback_replacements"]+=1
                    emit(dict(kind="rollback",seed=seed,mode=mode,before=before,after=after,
                              before_db_sha256=sha256(old_bytes).hexdigest(),
                              after_db_sha256=sha256(genesis).hexdigest()))
                    call("rolled-read",request(),"read")
                    call("rolled-grow",request(one,three),"admitted")
                else:
                    alias=replace(three,size=4)
                    need(alias.root!=checkpoint(4).root,"alias control differs")
                    call("signed-size-alias",request(one,alias,path=consistency(scope,leaves[:3],1)),"admitted")
                    call("alias-read",request(),"read")
                    call("actual-four-denied",request(alias,checkpoint(4),revision=1,path=()),"invalid")
                counts["genesis"]+=1
                counts["terminal_states"]+=1
                emit(dict(kind="terminal",seed=seed,mode=mode,state=state()))
    expected={"calls":56,"read":14,"admitted":8,"unchanged":4,"conflict":10,
              "invalid":8,"auth-denied":8,"killed-before-commit":2,"killed-after-commit":2,
              "commits":10,"races":2,"rollback_replacements":2,"genesis":8,"terminal_states":8}
    need(dict(counts)==expected,"inventory differs: "+str(counts))
    (out/"fixtures.json").write_bytes(wire(fixtures)+b"\n")
    summary=dict(commit=subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip(),
        machine=platform.machine(),sqlite=__import__("sqlite3").sqlite_version,
        qualification=QUALIFICATION,counts=dict(counts),signed_receipts=26,
        authority="NONE",ack_status="UNKNOWN",production_admitted=False,
        independent_admin=False,physical_independence=False,power_loss_qualified=False,
        global_freshness=False,semantic_history_validation=False)
    (out/"summary.json").write_bytes(wire(summary)+b"\n")
    with (out/"sha256.txt").open("x",encoding="ascii") as f:
        for name in ("cases.jsonl","fixtures.json","summary.json"):
            with (out/name).open("rb") as source:
                f.write(__import__("hashlib").file_digest(source,"sha256").hexdigest()+"  "+name+"\n")
    print(json.dumps(summary,sort_keys=True))


if __name__=="__main__":
    if len(sys.argv)==5 and sys.argv[1]=="--worker":
        worker(Path(sys.argv[2]),Path(sys.argv[3]),sys.argv[4])
    else:
        p=argparse.ArgumentParser()
        p.add_argument("--output",required=True,type=Path)
        run(p.parse_args().output)
