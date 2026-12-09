#!/usr/bin/env python3
"""Frozen same-host stateful quorum experiment; no external targets or services."""
import argparse
from collections import Counter
from dataclasses import replace
from hashlib import sha256, file_digest
from itertools import product
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"repository-preflight"))
from stateful_witness import initialize, snapshot, sign_log, cp, check_receipt, parse, wire
from quorum_witness import fingerprint
from stateful_quorum import Group, Entry, challenge, certificate
from transparency_tree import root, consistency
from transparency_verifier import Checkpoint, as_wire
from intent_model import InvalidIntent
from run_stateful_witness import keypair, wait_marker

QUALIFICATION="STATEFUL_QUORUM_COMPOSITION_ONLY"
WORKER=Path(__file__).resolve().with_name("run_stateful_witness.py")


def require(ok,message):
    if not ok:
        raise AssertionError(message)


def digest(text):
    return sha256(text.encode("ascii")).hexdigest()


def entry_wire(e):
    return dict(member=e.member,request_hex=e.request.hex(),receipt_hex=e.receipt.hex())


def run(out):
    out.mkdir(parents=True,exist_ok=False)
    counts=Counter()
    accepted=Counter()
    unique_certificates=set()
    fixtures=[]
    with tempfile.TemporaryDirectory() as work,(out/"cases.jsonl").open("xb") as evidence:
        base=Path(work)
        def emit(row):
            evidence.write(wire(dict(row,authority="NONE",ack_status="UNKNOWN",
                                      production_admitted=False))+b"\n")
            evidence.flush()
            counts[row["kind"]]+=1

        for seed in range(2):
            folder=base/str(seed)
            folder.mkdir(mode=0o700)
            keypair(folder,"log")
            log_key,log_public=folder/"log.key",folder/"log.pub"
            members=tuple(folder/str(i) for i in range(4))
            for member in members:
                member.mkdir(mode=0o700)
                keypair(member,"witness")
                shutil.copyfile(log_public,member/"log.pub")
            publics=tuple(p/"witness.pub" for p in members)
            scope=digest(f"ChunkShift.StatefulQuorumScopeLab.v1:{seed}")
            group=Group(scope,fingerprint(log_public),tuple(fingerprint(p) for p in publics))
            payloads=tuple(bytes.fromhex(digest(f"payload:{seed}:{i if seed==0 else i%3}"))
                           for i in range(5))
            fork=payloads[:3]+(bytes.fromhex(digest(f"fork:{seed}:3")),)+payloads[4:]
            def checkpoint(size,history=payloads):
                return Checkpoint(scope,size,root(scope,history[:size]))
            one,two,old,new,other=(checkpoint(1),checkpoint(2),checkpoint(3),
                                  checkpoint(5),checkpoint(5,fork))
            require(new!=other,"fork not distinct")
            sessions={label:digest(f"ChunkShift.StatefulQuorumSessionLab.v1:{seed}:{label}")
                      for label in ("warm","lost","initial","split","fresh-old","joint")}
            genesis=[]
            for i,member in enumerate(members):
                local=group.local(i)
                (member/"policy.json").write_bytes(wire(local.__dict__))
                initial=sign_log(log_key,local,one)
                initialize(member/"state.db",local,member/"log.pub",initial)
                genesis.append(initial)
            fixtures.append(dict(seed=seed,group=dict(scope=scope,log=group.log,members=group.members,
                threshold=3),log_public=log_public.read_text(),publics=[p.read_text() for p in publics],
                payloads=[x.hex() for x in payloads],fork=[x.hex() for x in fork],
                sessions=sessions,genesis=genesis))
            def state(i):
                return snapshot(members[i]/"state.db",group.local(i),members[i]/"log.pub")

            def make(i,candidate,session,history=payloads,path=None):
                retained=state(i)
                previous=cp(retained["checkpoint"])
                if path is None:
                    path=consistency(scope,history[:candidate.size],previous.size)
                return wire(dict(op="admit",challenge=challenge(group,sessions[session],candidate,i),
                    expected=as_wire(previous),revision=retained["revision"],
                    candidate=sign_log(log_key,group.local(i),candidate),
                    proof=[x.hex() for x in path]))

            serial=0
            def call(i,label,raw,expected,cut=False):
                nonlocal serial
                serial+=1
                before=state(i)
                marker=members[i]/f"call-{serial}"
                marker.mkdir()
                phase="after-commit" if cut else "none"
                p=subprocess.Popen([sys.executable,"-B",str(WORKER),"--worker",
                    str(members[i]),str(marker),phase],stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,stderr=subprocess.PIPE)
                try:
                    p.stdin.write(raw+b"\n")
                    p.stdin.flush()
                    wait_marker(p,marker/"ready")
                    p.stdin.write(b"G")
                    p.stdin.flush()
                    if cut:
                        wait_marker(p,marker/phase)
                        p.kill()
                    stdout,stderr=p.communicate(timeout=20)
                finally:
                    if p.poll() is None:
                        p.kill()
                        p.communicate(timeout=10)
                require(not stderr,"worker stderr")
                after=state(i)
                reply=None
                if cut:
                    require(p.returncode==-9 and not stdout,"cut returned receipt")
                    status="killed-after-commit"
                else:
                    require(p.returncode==0 and stdout.endswith(b"\n"),"worker failed")
                    reply=parse(stdout[:-1])
                    status=reply["body"]["status"] if "body" in reply else reply["status"]
                require(status==expected,"unexpected status "+label+":"+status)
                if status in ("admitted","killed-after-commit"):
                    req=parse(raw)
                    require(after==dict(checkpoint=req["candidate"]["body"]["checkpoint"],
                        revision=before["revision"]+1,envelope=req["candidate"]),"wrong commit")
                    counts["commits"]+=1
                else:
                    require(after==before,"unexpected mutation")
                if status in ("admitted","unchanged","read"):
                    check_receipt(group.local(i),publics[i],raw,reply,after,status)
                    counts["signed_receipts"]+=1
                    result=Entry(i,raw,wire(reply))
                else:
                    require(reply is None if cut else reply==dict(status=status),"wrong refusal")
                    result=None
                counts[status]+=1
                emit(dict(kind="call",seed=seed,serial=serial,member=i,label=label,
                    request_hex=raw.hex(),reply=reply,before=before,after=after,status=status,
                    pid=p.pid,exitcode=p.returncode,cut_observed=cut and (marker/phase).exists()))
                return result

            def admit(i,label,candidate,session,expected,history=payloads,path=None):
                return call(i,label,make(i,candidate,session,history,path),expected)

            def verdict(g,keys,session,candidate,entries):
                try:
                    ids=certificate(g,log_public,keys,session,candidate,tuple(entries))
                except (ValueError,InvalidIntent):
                    return False,()
                return True,ids

            def matrix(stage,candidate,session,pool,expected_members):
                require(tuple(sorted(pool))==expected_members,"available receipt pool differs")
                for mask in product((False,True),repeat=4):
                    selected=tuple(i for i in range(4) if mask[i] and i in pool)
                    entries=tuple(pool[i] for i in selected)
                    expected=len(selected)>=3
                    actual,ids=verdict(group,publics,sessions[session],candidate,entries)
                    require(actual==expected and ids==(selected if expected else ()),
                            "subset verdict differs")
                    accepted[stage]+=int(actual)
                    if actual:
                        unique_certificates.add((seed,stage,selected))
                    emit(dict(kind="subset",seed=seed,stage=stage,candidate=as_wire(candidate),
                        session=sessions[session],available=mask,signers=selected,
                        entries=[entry_wire(e) for e in entries],certificate_valid=actual))

            def reject(label,g,keys,session,candidate,entries):
                actual,ids=verdict(g,keys,session,candidate,entries)
                require(not actual and not ids,"negative certificate accepted: "+label)
                emit(dict(kind="negative",seed=seed,label=label,
                    group=dict(scope=g.scope,log=g.log,members=g.members,threshold=3),
                    public_order=[publics.index(p) for p in keys],session=session,
                    candidate=as_wire(candidate),entries=[entry_wire(e) for e in entries],
                    certificate_valid=False))

            admit(0,"warm",two,"warm","admitted")
            lost=make(3,old,"lost")
            call(3,"lost",lost,"killed-after-commit",True)
            # Same collection challenge for read and subsequent equal request:
            # receipt digest and operation type must distinguish these.
            read=call(3,"readback",wire(dict(op="read",
                challenge=challenge(group,sessions["initial"],old,3))),"read")
            call(3,"stale-replay",lost,"conflict")
            initial={i:admit(i,"initial",old,"initial","unchanged" if i==3 else "admitted")
                     for i in range(4)}
            require([state(i)["revision"] for i in range(4)]==[2,1,1,1],
                    "revision skew control differs")
            matrix("initial-old",old,"initial",initial,(0,1,2,3))
            snapshots=tuple((p/"state.db").read_bytes() for p in members)
            initial_states=tuple(state(i) for i in range(4))
            fixtures[-1]["old_db_sha256"]=[sha256(raw).hexdigest() for raw in snapshots]

            def rollback(i,label):
                db=members[i]/"state.db"
                require(not (members[i]/"state.db-journal").exists(),"active journal")
                before=state(i)
                before_hash=sha256(db.read_bytes()).hexdigest()
                replacement=members[i]/"restore"
                with replacement.open("xb") as f:
                    f.write(snapshots[i])
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(replacement,db)
                fd=os.open(members[i],os.O_RDONLY|os.O_DIRECTORY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
                after=state(i)
                require(after==initial_states[i] and db.read_bytes()==snapshots[i],
                        "rollback control differs")
                emit(dict(kind="rollback",seed=seed,member=i,label=label,before=before,
                    after=after,before_db_sha256=before_hash,
                    after_db_sha256=sha256(snapshots[i]).hexdigest()))

            left={i:admit(i,"split-new",new,"split","admitted") for i in (0,1)}
            right={i:admit(i,"split-fork",other,"split","admitted",fork) for i in (2,3)}
            for i in range(4):
                admit(i,"opposite",other if i<2 else new,"split","invalid",path=())
            matrix("honest-split-new",new,"split",left,(0,1))
            matrix("honest-split-fork",other,"split",right,(2,3))
            for i in range(4):
                admit(i,"fresh-old",old,"fresh-old","invalid",path=())
            matrix("fresh-old-denied",old,"fresh-old",{},())
            historical=tuple(initial.values())
            ok,ids=verdict(group,publics,sessions["initial"],old,historical)
            require(ok and ids==(0,1,2,3),"historical certificate changed")
            emit(dict(kind="historical",seed=seed,session=sessions["initial"],
                candidate=as_wire(old),entries=[entry_wire(e) for e in historical],
                certificate_valid=True,currentness=False))

            rollback(2,"one-equivocator")
            left[2]=admit(2,"rejoin-new",new,"split","admitted")
            matrix("one-equivocator-new",new,"split",left,(0,1,2))
            matrix("one-equivocator-fork",other,"split",right,(2,3))
            rollback(1,"two-equivocators")
            right[1]=admit(1,"rejoin-fork",other,"split","admitted",fork)
            matrix("two-equivocators-new",new,"split",left,(0,1,2))
            matrix("two-equivocators-fork",other,"split",right,(1,2,3))
            for i in (0,1,2):
                rollback(i,"joint")
            joint={i:admit(i,"joint-old",old,"joint","unchanged") for i in (0,1,2)}
            admit(3,"joint-denied",old,"joint","invalid",path=())
            matrix("joint-rollback-old",old,"joint",joint,(0,1,2))

            a=tuple(initial[i] for i in range(3))
            def negative(label,entries,g=group,keys=publics,s=sessions["initial"],candidate=old):
                reject(label,g,keys,s,candidate,entries)
            negative("duplicate",(a[0],a[0],a[1]))
            negative("wrong-session",a,s=sessions["joint"])
            negative("foreign-policy",a,g=replace(group,members=group.members[:2]+group.members[2:][::-1]))
            negative("wrong-candidate",a,candidate=new)
            negative("mixed-candidate",tuple(left.values())+(right[3],),s=sessions["split"],candidate=new)
            negative("read-receipt",a+(read,))
            altered=parse(initial[3].receipt)
            altered["signature"]="00"*64
            negative("bad-extra",a+(replace(initial[3],receipt=wire(altered)),))
            negative("bool-member",(replace(a[0],member=False),a[1],a[2]))
            negative("mismatched-request",(replace(a[0],receipt=a[1].receipt),a[1],a[2]))
            negative("mixed-session",(joint[0],a[1],a[2]))
            negative("foreign-signer",a,keys=(publics[1],publics[0],publics[2],publics[3]))
            for i in range(4):
                emit(dict(kind="terminal",seed=seed,member=i,state=state(i)))

    expected={"call":52,"admitted":20,"unchanged":8,"read":2,"conflict":2,
              "invalid":18,"killed-after-commit":2,"commits":22,"signed_receipts":30,
              "subset":288,"rollback":10,"negative":22,"historical":2,"terminal":8}
    stage_counts={"initial-old":10,"honest-split-new":0,"honest-split-fork":0,
                  "fresh-old-denied":0,"one-equivocator-new":4,"one-equivocator-fork":0,
                  "two-equivocators-new":4,"two-equivocators-fork":4,"joint-rollback-old":4}
    require(dict(counts)==expected and dict(accepted)==stage_counts and
            len(unique_certificates)==18,"frozen inventory differs")
    (out/"fixtures.json").write_bytes(wire(fixtures)+b"\n")
    summary=dict(commit=subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip(),
        machine=platform.machine(),sqlite=__import__("sqlite3").sqlite_version,
        qualification=QUALIFICATION,counts=dict(counts),accepted_by_stage=dict(accepted),
        subset_valid=26,subset_denied=262,unique_stage_certificates=18,observations=382,genesis=8,keys=10,
        authority="NONE",ack_status="UNKNOWN",production_admitted=False,
        independent_admin=False,physical_independence=False,global_freshness=False,
        distributed_consensus=False,semantic_history_validation=False)
    (out/"summary.json").write_bytes(wire(summary)+b"\n")
    with (out/"sha256.txt").open("x",encoding="ascii") as f:
        for name in ("cases.jsonl","fixtures.json","summary.json"):
            with (out/name).open("rb") as source:
                f.write(file_digest(source,"sha256").hexdigest()+"  "+name+"\n")
    print(json.dumps(summary,sort_keys=True))


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--output",required=True,type=Path)
    run(p.parse_args().output)
