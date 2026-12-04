"""Hosted-only, intentionally noncooperating mutation of a private fixture."""
import json
import os
import sys
from integrated_crash_oracle import require,sha,fixture_witness
from private_anchor_io import Identity,inode
from lease_lifetime_cases import assert_no_children,contend
from run_anchor_lease_lifetime import run_matrix
from run_integrated_pack_admission import capture
from run_reconciliation_unstable import write_exact,sync_dir
from run_integrated_pack_native_eio import cold,cold_fd
from pack_retained_checkpoint import observe_parked
from pack_native_eio_oracle import output_inventory,no_phase_verifier
from pack_fd_lifecycle import prove
from pack_negative_oracle import check_provenance
from pack_observation_oracle import verify as positive,verifier_receipt
from pack_instability_oracle import MODES,candidate,transition,capture_check,second_diagnostic,refusal
from intent_framing import encode_history
from intent_model import Binding,Kind,Record
from anchor_framing import Record as AnchorRecord,encode
from run import LAB,invoke
import pack_appearance_oracle as appearance_oracle
import pack_retained_instability_oracle as retained_oracle
import pack_retained_namespace_oracle as namespace_oracle


def case(mode,point,device,source,data,anchors,evidence,*,appearance=False,retained=False,namespace=False):
    require(type(namespace) is bool and (not namespace or retained),"invalid retained namespace mode")
    require(type(appearance) is bool and type(retained) is bool and not (appearance and retained),
            "invalid instability mode")
    suite,name=mode.split("-",1)
    pinned=evidence/(suite+"-source.pack")
    fixture=(json.loads((evidence/(suite+"-fixture.stdout")).read_text()) if pinned.exists()
             else invoke(["integrated-fixture",suite,pinned],evidence,suite+"-fixture"))
    raw=pinned.read_bytes()
    fixture_witness(raw,fixture,suite)
    altered,new_fixture=(appearance_oracle.candidate if appearance else namespace_oracle.candidate if namespace else retained_oracle.candidate if retained else candidate)(name,raw,fixture,suite)
    identity=Identity(bytes.fromhex("cd"*32),bytes.fromhex("ab"*32))
    binding=Binding("01"*32,fixture["pack_id"],sha(raw),len(raw))
    ledger,anchor=encode_history(identity.ledger,(Record(Kind.INTENT,binding),Record(Kind.PREPARED,binding)))
    first={"anchor.lab":encode(AnchorRecord(identity,anchor)),"intent.lab":ledger,"pack.lab":raw}
    if appearance:
        del first["pack.lab"]
    second=dict(first)
    if altered is None:
        second.pop("pack.lab",None)
    else:
        second["pack.lab"]=altered
    path=point/mode
    path.mkdir(mode=0o700)
    for n,v in first.items():
        write_exact(path/n,v,True)
    sync_dir(path);sync_dir(point)
    dev,ino=inode(path.stat())
    require(dev==device.stat().st_rdev,"wrong fixture device")
    label=mode+"-observer"
    def snapshot(stage,images):
        prefix="physical-"+mode+"-"+stage
        state=capture(path,None,evidence,prefix)
        capture_check(state,images)
        for n,v in images.items():
            require((evidence/(prefix+"-"+n+".bin")).read_bytes()==v,"capture bytes differ")
        return state
    before=snapshot("before",first)
    owner_ino=0 if appearance else before["members"]["pack.lab"]["inode"][1]
    changed=None
    witness=None
    def activate():
        nonlocal changed,witness
        # Only the test supervisor intentionally bypasses the cooperative lease.
        if appearance and altered is not None:
            require(not os.path.lexists(path/"pack.lab"),"Pack already appeared")
            staged=point/(mode+"-appearance")
            write_exact(staged,altered,True)
            staged_inode=inode(staged.stat())
            require(staged_inode[0]==dev and staged_inode[1]>0,"wrong staged identity")
            os.rename(staged,path/"pack.lab")
            require(not staged.exists() and inode((path/"pack.lab").stat())==staged_inode,
                    "appearance identity differs")
            sync_dir(point)
        elif retained and name=="metadata-only":
            from private_anchor_io import owned,READ_FLAGS
            with owned(os.open(path/"pack.lab",READ_FLAGS)) as fd:
                st=os.fstat(fd)
                require(list(inode(st))==before["members"]["pack.lab"]["inode"],"metadata target differs")
                os.utime(fd,ns=(st.st_atime_ns,st.st_mtime_ns-1_000_000_000))
                os.fsync(fd)
        elif name=="in-place":
            write_exact(path/"pack.lab",altered)
        elif name in ("identical-replace","different-replace"):
            replacement=point/(mode+"-replacement")
            write_exact(replacement,altered,True)
            require(inode(replacement.stat())!=tuple(before["members"]["pack.lab"]["inode"]),
                    "replacement reused live inode")
            os.replace(replacement,path/"pack.lab")
            require(not replacement.exists(),"replacement still exists")
            sync_dir(point)
        elif name=="remove":
            (path/"pack.lab").unlink()
        if name not in ("control","absent-control"):
            sync_dir(path)
        changed=snapshot("changed",second)
        witness=(appearance_oracle.transition(name,before,changed,first,second,raw,owner_ino)
                 if appearance else namespace_oracle.transition(name,before,changed,first,second)
                 if namespace else retained_oracle.transition(name,before,changed,first,second)
                 if retained else transition(name,before,changed,first,second))
        return dict(mode=mode,authority="NONE",before=before,changed=changed,transition=witness)
    script=LAB/("integrated_pack_observer_appearance_checkpoint.py" if appearance else
                "integrated_pack_observer_retained_checkpoint.py" if retained else
                "integrated_pack_observer_instability_checkpoint.py")
    command=[sys.executable,"-B",str(script),str(path),str(evidence),label,str(dev),str(ino),
             "cd"*32,"ab"*32,binding.transaction,binding.pack,binding.digest,str(binding.length),
             str(owner_ino)]
    output_inventory(evidence,label,True)
    assert_no_children(evidence,mode+"-before-observer")
    detached=namespace and name!="control"
    code,out,err,traces,barrier=observe_parked(command,path,evidence,label,first,fixture,before,suite,
                activate,cold,second_snapshot=not retained,mutation_images=second,first_absent=appearance,
                retained_mutation=retained,detached=detached,cold_detached=cold_fd if detached else None)
    assert_no_children(evidence,mode+"-after-observer")
    require(changed is not None and witness is not None,"missing physical transition")
    after=snapshot("after",second)
    require(changed==after,"observer changed mutated fixture")
    require(pinned.read_bytes()==raw,"pinned source changed")
    require(barrier["mutation"]==dict(mode=mode,authority="NONE",before=before,changed=changed,
                                     transition=witness),"transition receipt differs")
    def load(n):return json.loads((evidence/n).read_text())
    receipts=[]
    retained_changed=retained and name!="control"
    phases=(("first",before,first,fixture),("second",changed,second,new_fixture))
    if retained_changed:
        no_phase_verifier(evidence,label,"second")
        phases=phases[:1]
    for phase,state,images,expected_fixture in phases:
        p=label+"-"+phase
        if "pack.lab" not in images:
            no_phase_verifier(evidence,label,phase)
            continue
        ready=load(p+"-ready.json");row=load(p+".stdout")
        require((evidence/(p+".stderr")).read_bytes()==b"","valid Pack verifier failed")
        def fields(suffix):
            return {k:v.strip() for k,v in (line.split(":",1) for line in
                    (evidence/(p+suffix)).read_text().splitlines() if ":" in line)}
        check_provenance(load(p+"-fd-inventory.json"),ready,state,path,
                fields("-retained-pack-fdinfo.txt"),fields("-pack-fdinfo.txt"),fields("-lease-fdinfo.txt"))
        verifier_receipt(ready,row,row["pid"],row["fd"],state["members"]["pack.lab"]["inode"],
                         row["mount"],images["pack.lab"],suite,expected_fixture)
        require((evidence/(p+"-release.txt")).read_bytes()==b"verify\n" and
                load(p+"-held-contender.json")==dict(returncode=23,stdout="blocked\n",stderr=""),
                "wrong verifier release or contention")
        receipts.append(row)
    marker=barrier["marker"]
    if appearance:
        require(marker["verifier"] is None and len(receipts)==int(altered is not None),"wrong appearance history")
        mounts=[]
        for stage in ("checkpoint","release"):
            info=(evidence/(label+"-"+stage+"-lease-fdinfo.txt")).read_text()
            fields={k:v.strip() for k,v in (l.split(":",1) for l in info.splitlines() if ":" in l)}
            mounts.append(int(fields["mnt_id"]))
        require(mounts[0]==mounts[1] and (not receipts or receipts[0]["mount"]==mounts[0]),
                "appearance mount changed")
        appearance_oracle.diagnostic(load("checkpoint-"+label+"-second-observed.json"),
            marker["pid"],marker["lease_fd"],receipts[0] if receipts else None,second,changed)
    elif retained:
        require(receipts[0]==marker["verifier"] and len(receipts)==(1 if retained_changed else 2) and
                (retained_changed or (receipts[0]["pid"]!=receipts[1]["pid"] and
                                      receipts[0]["mount"]==receipts[1]["mount"])),
                "wrong retained verifier history")
    else:
        require(receipts[0]==marker["verifier"] and
                (len(receipts)==1 or (receipts[0]["pid"]!=receipts[1]["pid"] and
                                     receipts[0]["mount"]==receipts[1]["mount"])),"wrong verifier history")
        second_diagnostic(load("checkpoint-"+label+"-second-observed.json"),marker["pid"],marker["lease_fd"],
                          receipts[1] if len(receipts)==2 else None,second,changed)
    unstable=name not in ("control","absent-control")
    projected=namespace_oracle.normalize(traces,path,barrier) if detached else traces
    proof=prove(projected,marker["pid"],marker["lease_fd"],path,script,receipts,checkpoint=barrier,
                second_snapshot=not retained,unstable=unstable and not retained,
                second_absent=altered is None and not retained,first_absent=appearance,retained_changed=retained_changed)
    if detached:
        proof["trace_bytes"]=namespace_oracle.retained_bytes(projected[str(marker["pid"])],projected,path,proof,raw)
        detached_row=load("physical-"+label+"-detached.json")
        require(detached_row["inode"]==before["members"]["pack.lab"]["inode"] and detached_row["nlink"]==0 and
                (evidence/("physical-"+label+"-detached.bin")).read_bytes()==raw and
                detached_row["sha256"]==sha(raw),"detached capture differs")
        proof["detached_inode"]=detached_row
    elif retained:
        proof["trace_bytes"]=retained_oracle.trace_bytes(traces[str(marker["pid"])],traces,path,proof,raw,altered)
    emitted=output_inventory(evidence,label,unstable,absent=appearance and not unstable)
    if unstable:
        (retained_oracle.refusal if retained else refusal)(code,out,err,emitted)
        row=None
    else:
        require(code==0 and err=="","positive instability control failed")
        row=json.loads(out)
        require(positive(suite+("-prepared-absent" if appearance else "-prepared-present"),row,before,after,fixture,raw)==
                ("PREPARED_PACK_MISSING" if appearance else "PREPARED_PACK_EXACT_REVIEW") and
                row["verifiers"]==receipts and row["pid"]==marker["pid"] and row["lease_fd"]==marker["lease_fd"],
                "positive control differs")
        require(load("snapshot-"+label+".json")==row["snapshots"],"control snapshot manifest differs")
        for n,v in first.items():
            require((evidence/(label+"-"+n+".bin")).read_bytes()==v and
                    all((evidence/(f"snapshot-{label}-{p}-{n}.bin")).read_bytes()==v for p in ("first","second")),
                    "control snapshot bytes differ")
    (evidence/(label+"-fd-lifecycle.json")).write_text(json.dumps(proof))
    require(load(label+"-held-contender.json")==dict(returncode=23,stdout="blocked\n",stderr=""),
            "missing initial contender")
    final=contend(path,evidence,mode+"-final","acquired")
    return dict(mode=mode,observer=row,returncode=code,transition=witness,checkpoint=barrier,
                fd_lifecycle=proof,verifiers=receipts,unchanged_after_mutation=True,
                final_contention=final,authority="NONE",outcome="pass")


if __name__=="__main__":
    run_matrix(MODES,case,evidence_name="repository-integrated-pack-instability-evidence",
               qualification="integrated-pack-instability-only")
