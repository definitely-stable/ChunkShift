"""Separate hosted ext4 physical invalid/binding mismatch qualification."""
import json
import os
import signal
import subprocess
import sys
from integrated_crash_oracle import require,sha,fixture_witness
from private_anchor_io import Identity,inode
from lease_lifetime_cases import assert_no_children,contend
from run_anchor_lease_lifetime import run_matrix
from run_reconciliation_negative import capture
from run_reconciliation_unstable import write_exact,sync_dir
from pack_lease_trace_oracle import SYSCALLS
from pack_fd_lifecycle import prove
from pack_negative_oracle import MODES,ERRORS,fixture_check,verdict_check,refusal_trace,check_provenance,valid_trace
from intent_framing import encode_history
from intent_model import Binding,Kind,Record
from anchor_framing import Record as AnchorRecord,encode
from run import ROOT,LAB,invoke


def mutate(name,raw,fixture):
    # Explicit fixture construction; the independent oracle separately checks
    # every byte, expected binding and valid foreign layout.
    offsets={"header":0,"payload":64,"logical-key":65741,
             "directory":65610,"footer":65746,"trailer":65842,"foreign-id":16}
    candidate=bytearray(raw)
    if name in offsets:
        candidate[offsets[name]]^=1
    elif name=="truncated":
        del candidate[-1:]
    digest=sha(raw)
    if name=="wrong-digest":
        digest=bytes([int(digest[:2],16)^1]).hex()+digest[2:]
    pack_id=fixture["pack_id"]
    if name=="wrong-expected-id":
        pack_id=bytes([int(pack_id[:2],16)^1]).hex()+pack_id[2:]
    binding=Binding("01"*32,pack_id,digest,len(raw)+(name=="wrong-length"))
    return bytes(candidate),binding


def traced(command,evidence,label):
    prefix=evidence/(label+"-trace")
    args=["strace","-ff","-ttt","-yy","-x","-s","4096","-qq",
          "-e","trace="+SYSCALLS,"-o",str(prefix),*command]
    with subprocess.Popen(args,cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                          text=True,encoding="utf-8",start_new_session=True,close_fds=True) as child:
        try:
            out,err=child.communicate(timeout=180)
        finally:
            if child.poll() is None:
                os.killpg(child.pid,signal.SIGKILL)
                child.wait(timeout=30)
    (evidence/(label+".stdout")).write_text(out,encoding="utf-8")
    (evidence/(label+".stderr")).write_text(err,encoding="utf-8")
    traces={p.suffix[1:]:p.read_text(encoding="utf-8") for p in evidence.glob(label+"-trace.*")}
    require(bool(traces),"missing independent trace")
    return child.returncode,out,err,traces


def case(mode,point,device,source,data,anchors,evidence):
    suite,name=mode.split("-",1)
    pinned=evidence/(suite+"-source.pack")
    if not pinned.exists():
        fixture=invoke(["integrated-fixture",suite,pinned],evidence,suite+"-fixture")
    else:
        fixture=json.loads((evidence/(suite+"-fixture.stdout")).read_text(encoding="utf-8"))
    raw=pinned.read_bytes()
    fixture_witness(raw,fixture,suite)
    candidate,binding=mutate(name,raw,fixture)
    mutation=fixture_check(name,raw,candidate,binding.__dict__,fixture,suite)
    (evidence/(mode+"-mutation.json")).write_text(json.dumps(mutation),encoding="utf-8")
    identity=Identity(bytes.fromhex("cd"*32),bytes.fromhex("ab"*32))
    ledger,anchor=encode_history(identity.ledger,(Record(Kind.INTENT,binding),Record(Kind.PREPARED,binding)))
    path=point/mode
    path.mkdir(mode=0o700)
    write_exact(path/"anchor.lab",encode(AnchorRecord(identity,anchor)),True)
    write_exact(path/"intent.lab",ledger,True)
    write_exact(path/"pack.lab",candidate,True)
    sync_dir(path);sync_dir(point)
    dev,ino=inode(path.stat())
    require(dev==device.stat().st_rdev,"wrong fixture device")
    owner=(path/"pack.lab").stat().st_ino
    before=capture(path,None,evidence,mode+"-before")
    label=mode+"-observer"
    command=[sys.executable,"-B",str(LAB/"integrated_pack_observer.py"),
             str(path),str(evidence),label,str(dev),str(ino),"cd"*32,"ab"*32,
             binding.transaction,binding.pack,binding.digest,str(binding.length),str(owner)]
    code,out,err,traces=traced(command,evidence,label)
    after=capture(path,None,evidence,mode+"-after")
    require(before==after and set(before["members"])=={"anchor.lab","intent.lab","pack.lab"},
            "fixture metadata changed")
    for n,expected in (("anchor.lab",encode(AnchorRecord(identity,anchor))),("intent.lab",ledger),("pack.lab",candidate)):
        require((evidence/(mode+"-before-"+n+".bin")).read_bytes()==expected==
                (evidence/(mode+"-after-"+n+".bin")).read_bytes(),"physical fixture changed")
    emitted=sorted(p.name for p in evidence.glob(label+"-*.bin"))+sorted(
        p.name for p in evidence.glob("snapshot-"+label+"*"))
    first=label+"-first"
    ro=(evidence/(first+".stdout")).read_text(encoding="utf-8")
    re=(evidence/(first+".stderr")).read_text(encoding="utf-8")
    verdict=verdict_check(name,code,out,err,ro,re,emitted)
    def load(n):return json.loads((evidence/n).read_text(encoding="utf-8"))
    require(load(label+"-held-contender.json")==dict(returncode=23,stdout="blocked\n",stderr=""),
            "missing blocked initial contender")
    phases=("first",) if name in ERRORS else ("first","second")
    for phase in phases:
        prefix=label+"-"+phase
        marker=load(prefix+"-ready.json")
        def fields(suffix):
            return {k:v.strip() for k,v in (line.split(":",1) for line in
                    (evidence/(prefix+suffix)).read_text(encoding="utf-8").splitlines() if ":" in line)}
        check_provenance(load(prefix+"-fd-inventory.json"),marker,before,path,
                         fields("-retained-pack-fdinfo.txt"),fields("-pack-fdinfo.txt"),fields("-lease-fdinfo.txt"))
        require((evidence/(prefix+"-release.txt")).read_bytes()==b"verify\n" and
                load(prefix+"-held-contender.json")==dict(returncode=23,stdout="blocked\n",stderr=""),
                "missing verifier release or blocked contender")
    if name in ERRORS:
        require(not list(evidence.glob(label+"-second-*")),"unexpected second snapshot")
        trace=refusal_trace(traces,path,command[2],load(first+"-ready.json"))
        lifecycle=prove(traces,trace["pid"],trace["lease_fd"],path,command[2],
                        [load(first+"-ready.json")],refusal=name)
        row=None
    else:
        row=json.loads(out)
        trace=valid_trace(traces,row,path,command[2])
        lifecycle=prove(traces,row["pid"],row["lease_fd"],path,command[2],row["verifiers"])
        require(row["directory_inode"]==before["directory"]["inode"] and row["names"]==sorted(before["members"]),
                "wrong observer identity or membership")
        expected={n:dict(bytes=m["size"],sha256=m["sha256"],inode=m["inode"]) for n,m in before["members"].items()}
        require(row["files"]==expected and row["snapshots"]==[
            dict(phase=p,names=sorted(expected),files=expected) for p in phases] and
            load("snapshot-"+label+".json")==row["snapshots"],"wrong actual snapshot receipt")
        require(set(emitted)=={label+"-"+n+".bin" for n in expected}|
                {"snapshot-"+label+"-"+p+"-"+n+".bin" for p in phases for n in expected}|
                {"snapshot-"+label+".json"},"wrong snapshot image inventory")
        for n in expected:
            reference=(evidence/(mode+"-before-"+n+".bin")).read_bytes()
            require((evidence/(label+"-"+n+".bin")).read_bytes()==reference,"wrong exported bytes")
            for phase in phases:
                require((evidence/("snapshot-"+label+"-"+phase+"-"+n+".bin")).read_bytes()==reference,
                        "wrong actual snapshot bytes")
        require(len({v["pid"] for v in row["verifiers"]})==2,"reused verifier")
        for phase,v in zip(phases,row["verifiers"]):
            prefix=label+"-"+phase
            marker=load(prefix+"-ready.json")
            require(load(prefix+".stdout")==v and (evidence/(prefix+".stderr")).read_bytes()==b"" and
                    v==dict(kind="pack-verified",**{k:marker[k] for k in
                           ("pid","fd","inode","major","minor","mount")},
                           pack_id=candidate[16:48].hex(),digest=sha(candidate),length=len(candidate),
                           suite=2 if suite=="sha256" else 1,frames=2,reader_closed=True),
                    "wrong full verified physical descriptor")
    (evidence/(label+"-lease-trace.json")).write_text(json.dumps(trace),encoding="utf-8")
    (evidence/(label+"-fd-lifecycle.json")).write_text(json.dumps(lifecycle),encoding="utf-8")
    require(pinned.read_bytes()==raw,"pinned fixture changed")
    assert_no_children(evidence,mode+"-after-observer")
    final=contend(path,evidence,mode+"-final","acquired")
    return dict(mode=mode,suite=suite,verdict=verdict,refusal=ERRORS.get(name),returncode=code,
                observer=row,lease_trace=trace,fd_lifecycle=lifecycle,mutation=mutation,unchanged=True,final_contention=final,
                authority="NONE",outcome="pass")


if __name__=="__main__":
    run_matrix(MODES,case,evidence_name="repository-integrated-pack-negatives-evidence",
               qualification="integrated-pack-negative-only")
