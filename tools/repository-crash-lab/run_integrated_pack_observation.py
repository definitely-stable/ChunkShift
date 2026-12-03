"""Hosted ext4 positive/absence integration matrix with real P0 fixtures."""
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
from pack_observation_oracle import MODES,CASES,verify,verifier_receipt
from intent_framing import encode_history
from intent_model import Binding,Kind,Record
from anchor_framing import Record as AnchorRecord,encode
from run import ROOT,LAB,invoke


def case(mode,point,device,source,data,anchors,evidence):
    suite,name=mode.split("-",1)
    count,present,owned,want=CASES[name]
    pinned=evidence/(suite+"-source.pack")
    if not pinned.exists():
        fixture=invoke(["integrated-fixture",suite,pinned],evidence,suite+"-fixture")
    else:
        fixture=json.loads((evidence/(suite+"-fixture.stdout")).read_text(encoding="utf-8"))
    raw=pinned.read_bytes()
    fixture_witness(raw,fixture,suite)
    identity=Identity(bytes.fromhex("cd"*32),bytes.fromhex("ab"*32))
    binding=Binding("01"*32,fixture["pack_id"],sha(raw),len(raw))
    history=(Record(Kind.INTENT,binding),Record(Kind.PREPARED,binding))[:count]
    ledger,anchor=encode_history(identity.ledger,history)
    path=point/mode
    path.mkdir(mode=0o700)
    write_exact(path/"anchor.lab",encode(AnchorRecord(identity,anchor)),True)
    write_exact(path/"intent.lab",ledger,True)
    if present:
        write_exact(path/"pack.lab",raw,True)
    sync_dir(path)
    sync_dir(point)
    dev,ino=inode(path.stat())
    require(dev==device.stat().st_rdev,"wrong fixture device")
    owner_ino=(path/"pack.lab").stat().st_ino if owned else 0
    before=capture(path,None,evidence,mode+"-before")
    label=mode+"-observer"
    command=[sys.executable,"-B",str(LAB/"integrated_pack_observer.py"),
             str(path),str(evidence),label,str(dev),str(ino),"cd"*32,"ab"*32,
             binding.transaction,binding.pack,binding.digest,str(binding.length),str(owner_ino)]
    with subprocess.Popen(command,cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                          text=True,encoding="utf-8",start_new_session=True,close_fds=True) as child:
        try:
            out,err=child.communicate(timeout=180)
        finally:
            if child.poll() is None:
                os.killpg(child.pid,signal.SIGKILL)
                child.wait(timeout=30)
    (evidence/(label+".stdout")).write_text(out,encoding="utf-8")
    (evidence/(label+".stderr")).write_text(err,encoding="utf-8")
    require(child.returncode==0 and err=="","integrated observer failed: "+err[-2000:])
    row=json.loads(out)
    require(row["pid"]==child.pid,"wrong observer PID")
    after=capture(path,None,evidence,mode+"-after")
    verdict=verify(mode,row,before,after,fixture,raw)
    require(verdict==want and set(row["files"])==set(before["members"]),"wrong integrated result")
    require({p.name for p in evidence.glob(label+"-*.bin")}==
            {label+"-"+n+".bin" for n in before["members"]},"unexpected observer output")
    for n in before["members"]:
        require((evidence/(label+"-"+n+".bin")).read_bytes()==
                (evidence/(mode+"-before-"+n+".bin")).read_bytes(),"actual observed image differs")
    require(json.loads((evidence/(f"snapshot-{label}.json")).read_text(encoding="utf-8"))==
            row["snapshots"],"separate snapshot manifest differs")
    require({p.name for p in evidence.glob(f"snapshot-{label}-*.bin")}==
            {f"snapshot-{label}-{phase}-{n}.bin" for phase in ("first","second")
             for n in before["members"]},"separate snapshot image inventory differs")
    for phase in ("first","second"):
        for n in before["members"]:
            require((evidence/(f"snapshot-{label}-{phase}-{n}.bin")).read_bytes()==
                    (evidence/(mode+"-before-"+n+".bin")).read_bytes(),
                    "separate actual snapshot bytes differ")
    if present:
        for phase,receipt in zip(("first","second"),row["verifiers"]):
            prefix=label+"-"+phase
            marker=json.loads((evidence/(prefix+"-ready.json")).read_text(encoding="utf-8"))
            actual=json.loads((evidence/(prefix+".stdout")).read_text(encoding="utf-8"))
            require(actual==receipt and (evidence/(prefix+"-release.txt")).read_bytes()==b"verify\n",
                    "verifier receipt or release differs")
            def fields(suffix):
                return {line.split(":",1)[0]:line.split(":",1)[1].strip()
                        for line in (evidence/(prefix+suffix)).read_text(encoding="utf-8").splitlines()
                        if ":" in line}
            held,child_fd,lease_fd=(fields(s) for s in ("-retained-pack-fdinfo.txt",
                        "-pack-fdinfo.txt","-lease-fdinfo.txt"))
            require(held["mnt_id"]==child_fd["mnt_id"]==lease_fd["mnt_id"]==str(receipt["mount"]) and
                    held["ino"]==child_fd["ino"]==str(receipt["inode"]) and
                    lease_fd["ino"]==str(before["directory"]["inode"][1]) and
                    held["pos"]==child_fd["pos"]=="0" and
                    all(int(f["flags"],8)&os.O_CLOEXEC and
                        int(f["flags"],8)&os.O_ACCMODE==os.O_RDONLY for f in (held,child_fd)),
                    "independent retained descriptor receipt differs")
            verifier_receipt(marker,actual,receipt["pid"],receipt["fd"],
                             before["members"]["pack.lab"]["inode"],receipt["mount"],raw,suite,fixture)
            require(json.loads((evidence/(prefix+"-held-contender.json")).read_text())==
                    dict(returncode=23,stdout="blocked\n",stderr=""),"verifier contender differs")
    require(pinned.read_bytes()==raw,"pinned fixture changed")
    assert_no_children(evidence,mode+"-after-observer")
    final=contend(path,evidence,mode+"-final","acquired")
    return dict(mode=mode,suite=suite,count=count,present=present,owned=owned,observer=row,
                verdict=verdict,binding=binding.__dict__,unchanged=True,final_contention=final,
                authority="NONE",outcome="pass")


if __name__=="__main__":
    run_matrix(MODES,case,evidence_name="repository-integrated-pack-observation-evidence",
               qualification="integrated-pack-observation-only")
