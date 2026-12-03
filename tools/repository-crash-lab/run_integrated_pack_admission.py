"""Hosted ext4 physical admission; no production mutation or recovery."""
import json
import os
import re
import stat
import sys
from integrated_crash_oracle import require,sha,fixture_witness
from private_anchor_io import Identity,inode,owned,READ_FLAGS
from lease_lifetime_cases import assert_no_children,contend
from run_anchor_lease_lifetime import run_matrix
from run_reconciliation_negative import metadata
from run_reconciliation_unstable import write_exact,sync_dir
from run_integrated_pack_negatives import traced,case as exact_case
from pack_fd_lifecycle import prove,events
from pack_admission_oracle import MODES,MAX,check_fixture,check_refusal
from intent_framing import encode_history
from intent_model import Binding,Kind,Record
from anchor_framing import Record as AnchorRecord,encode
from run import LAB,invoke


def capture(path,peer,evidence,label):
    """Bounded supervisor capture, never follow a link or open a FIFO."""
    def member(p,name):
        m=metadata(p)
        if stat.S_ISREG(m["mode"]):
            require(m["size"]<=MAX+1,"admission fixture too large")
            with owned(os.open(p,READ_FLAGS)) as fd:
                require(list(inode(os.fstat(fd)))==m["inode"],"fixture identity changed")
                with os.fdopen(os.dup(fd),"rb") as stream:
                    data=stream.read(MAX+2)
            require(len(data)==m["size"] and metadata(p)==m,"fixture bytes or metadata changed")
            m["sha256"]=sha(data)
            (evidence/(label+"-"+name+".bin")).write_bytes(data)
        elif stat.S_ISLNK(m["mode"]):
            m["target"]=os.readlink(p)
        elif stat.S_ISDIR(m["mode"]):
            m["entries"]=sorted(x.name for x in p.iterdir())
            require(not m["entries"],"unexpected child of Pack directory")
        else:
            require(stat.S_ISFIFO(m["mode"]),"unexpected fixture type")
        return m
    result=dict(directory=metadata(path),members={p.name:member(p,p.name) for p in sorted(path.iterdir())},
                peer_name=peer.name if peer is not None else None,
                peer=member(peer,"external-peer") if peer is not None and os.path.lexists(peer) else None)
    (evidence/(label+".json")).write_text(json.dumps(result),encoding="utf-8")
    return result


def case(mode,point,device,source,data,anchors,evidence):
    suite,name=mode.split("-",1)
    if name=="exact":
        # Reuse the full qualified positive pipeline, not a weaker local
        # approximation. Its separate regression controls stay in #560.
        row=exact_case(mode,point,device,source,data,anchors,evidence,run_regressions=False)
        return dict(row,admission="ACCEPTED_CONTROL",verifier_started=True)
    pinned=evidence/(suite+"-source.pack")
    if not pinned.exists():
        fixture=invoke(["integrated-fixture",suite,pinned],evidence,suite+"-fixture")
    else:
        fixture=json.loads((evidence/(suite+"-fixture.stdout")).read_text(encoding="utf-8"))
    raw=pinned.read_bytes()
    fixture_witness(raw,fixture,suite)
    identity=Identity(bytes.fromhex("cd"*32),bytes.fromhex("ab"*32))
    binding=Binding("01"*32,fixture["pack_id"],sha(raw),len(raw))
    ledger,anchor=encode_history(identity.ledger,(Record(Kind.INTENT,binding),Record(Kind.PREPARED,binding)))
    anchor_bytes=encode(AnchorRecord(identity,anchor))
    path=point/mode;path.mkdir(mode=0o700)
    write_exact(path/"anchor.lab",anchor_bytes,True)
    write_exact(path/"intent.lab",ledger,True)
    pack=path/"pack.lab";peer=None
    if name in ("symlink","dangling-symlink","hardlink"):
        peer=point/(mode+"-peer.lab")
        if name!="dangling-symlink":
            write_exact(peer,raw,True)
        if name=="hardlink":
            os.link(peer,pack)
        else:
            pack.symlink_to("../"+peer.name)
    elif name=="fifo":
        os.mkfifo(pack,0o600)
    elif name=="directory":
        pack.mkdir(mode=0o700);sync_dir(pack)
    else:
        write_exact(pack,bytes(0 if name=="empty" else MAX+1),True)
    sync_dir(path);sync_dir(point)
    dev,ino=inode(path.stat())
    require(dev==device.stat().st_rdev,"wrong fixture device")
    before=capture(path,peer,evidence,mode+"-before")
    label=mode+"-observer"
    command=[sys.executable,"-B",str(LAB/"integrated_pack_observer.py"),
             str(path),str(evidence),label,str(dev),str(ino),"cd"*32,"ab"*32,
             binding.transaction,binding.pack,binding.digest,str(binding.length),
             str(before["members"]["pack.lab"]["inode"][1])]
    code,out,err,traces=traced(command,evidence,label,stat_trace=True)
    after=capture(path,peer,evidence,mode+"-after")
    m=check_fixture(name,before,after,raw)
    for n,expected in (("anchor.lab",anchor_bytes),("intent.lab",ledger)):
        require((evidence/(mode+"-before-"+n+".bin")).read_bytes()==expected==
                (evidence/(mode+"-after-"+n+".bin")).read_bytes(),"changed history")
    for n in ("pack.lab","external-peer"):
        first=evidence/(mode+"-before-"+n+".bin")
        second=evidence/(mode+"-after-"+n+".bin")
        require(first.exists()==second.exists() and
                (not first.exists() or first.read_bytes()==second.read_bytes()),"changed fixture bytes")
    root=[(k,events(v)) for k,v in traces.items() if v and
          '"'+command[2]+'"' in v.splitlines()[0] and "execve(" in v.splitlines()[0]]
    require(len(root)==1,"missing unique observer trace")
    pid,seq=root[0]
    locks=[re.fullmatch(r"flock\((\d+)<"+re.escape(str(path))+r">, LOCK_EX\|LOCK_NB\)\s+= 0",c)
           for _,c in seq]
    locks=[m for m in locks if m]
    require(len(locks)==1,"wrong admission lease acquisition")
    proof=prove(traces,int(pid),int(locks[0][1]),path,command[2],[],admission=name)
    emitted=list(evidence.glob(label+"-*.bin"))+list(evidence.glob("snapshot-"+label+"*"))+\
            list(evidence.glob(label+"-first-*"))+list(evidence.glob(label+"-second-*"))
    verdict=check_refusal(name,code,out,err,emitted,proof,m)
    require(json.loads((evidence/(label+"-held-contender.json")).read_text())==
            dict(returncode=23,stdout="blocked\n",stderr=""),"missing blocked initial contender")
    (evidence/(label+"-fd-lifecycle.json")).write_text(json.dumps(proof),encoding="utf-8")
    require(pinned.read_bytes()==raw,"pinned fixture changed")
    assert_no_children(evidence,mode+"-after-observer")
    final=contend(path,evidence,mode+"-final","acquired")
    return dict(mode=mode,verdict=verdict,admission=name,returncode=code,observer=None,
                fd_lifecycle=proof,verifier_started=False,unchanged=True,final_contention=final,
                authority="NONE",outcome="pass")


if __name__=="__main__":
    run_matrix(MODES,case,evidence_name="repository-integrated-pack-admission-evidence",
               qualification="integrated-pack-admission-only")
