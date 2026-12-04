"""Live positive sequence and fresh canonical .prepare observer."""
import json
import sys
from integrated_crash_oracle import NAME,require,sha,fixture_witness
from private_anchor_io import Identity
from lease_lifetime_cases import assert_no_children,contend
from run_anchor_lease_lifetime import run_matrix
from run_integrated_pack_admission import capture
from run_integrated_pack_negatives import traced
from pack_process_cut_oracle import logical_capture,project
from pack_live_ack_oracle import MODES,STAGES,stage_check,stage_images,check_preparation,verify_history,root_lease
from pack_fd_lifecycle import prove
from pack_lease_trace_oracle import witness
from pack_negative_oracle import check_provenance
from pack_observation_oracle import verify
from pack_native_eio_oracle import output_inventory
from intent_framing import encode_history
from intent_model import Binding,Kind,Record
from anchor_framing import Record as AnchorRecord,encode
from run import LAB,invoke


def case(mode,point,device,source,data,anchors,evidence):
    suite=mode.split("-",1)[0];path=point/mode;pinned=evidence/(suite+"-source.pack")
    fixture=invoke(["integrated-fixture",suite,pinned],evidence,suite+"-fixture")
    raw=pinned.read_bytes();fixture_witness(raw,fixture,suite)
    identity=Identity(bytes.fromhex("cd"*32),bytes.fromhex("ab"*32))
    binding=Binding("01"*32,fixture["pack_id"],sha(raw),len(raw))
    records=(Record(Kind.INTENT,binding),Record(Kind.PREPARED,binding))
    ledger=encode_history(identity.ledger,records)[0]
    anchors=[encode(AnchorRecord(identity,encode_history(identity.ledger,records[:n])[1])) for n in range(3)]
    controller=LAB/"integrated_pack_live_ack_controller.py"
    code,out,err,trace=traced([sys.executable,"-B",str(controller),str(point),mode,
                             str(pinned),str(evidence),str(device.stat().st_rdev)],evidence,mode+"-controller")
    require(code==0 and err=="","live controller failed: "+err[-4000:])
    row=json.loads(out)
    require(row["mode"]==mode and row["acknowledged"] is True and row["lease_closed"] is True and
            row["authority"]=="NONE" and len({row["pid"],row["ledger_pid"],row["preparation_pid"]})==3,
            "wrong live controller receipt")
    require(list(row["states"])==list(STAGES),"wrong live stage order")
    def load(n):return json.loads((evidence/n).read_text())
    for stage in STAGES:
        prefix=mode+"-physical-"+stage
        state=load(prefix+".json")
        require(state==row["states"][stage],"live capture receipt differs")
        stage_check(state,{n:(evidence/(prefix+"-"+n+".bin")).read_bytes() for n in state["members"]},
                    stage_images(stage,ledger,anchors,raw),row["directory_inode"])
    verify_history(row["history"],row["receipts"],row["states"],ledger,anchors,row["ledger_pid"])
    require(check_preparation(row["markers"],row["preparation"],row["preparation_pid"],path,
            row["states"],raw,*row["preparation_fds"])==row["owner_inode"],"owner receipt differs")
    proof=root_lease(trace[str(row["pid"])],path,row["lease_fd"])
    assert_no_children(evidence,mode+"-after-controller")
    observed,lifecycle,final=fresh_observer(mode,path,evidence,row,row["states"]["released"],
                                           mode+"-physical-released",fixture,raw,binding)
    require(pinned.read_bytes()==raw,"source changed")
    return dict(mode=mode,controller=row,controller_lease=proof,observer=observed,fd_lifecycle=lifecycle,
                final_contention=final,unchanged=True,acknowledged=True,authority="NONE",outcome="pass")


def fresh_observer(mode,path,evidence,row,physical_state,physical_prefix,fixture,raw,binding,*,cut=None):
    suite=mode.split("-",1)[0]
    def load(n):return json.loads((evidence/n).read_text())
    before=logical_capture(physical_state);dev,ino=row["directory_inode"]
    label=mode+"-observer";script=LAB/"integrated_pack_observer_prepare.py"
    cmd=[sys.executable,"-B",str(script),str(path),str(evidence),label,str(dev),str(ino),
         "cd"*32,"ab"*32,binding.transaction,binding.pack,binding.digest,str(binding.length),str(row["owner_inode"])]
    code,out,err,original=traced(cmd,evidence,label)
    require(code==0 and err=="","fresh live ACK observer failed")
    observed=json.loads(out);after=logical_capture(capture(path,None,evidence,mode+"-after-observer"))
    require(observed["pid"] not in (row["pid"],row["ledger_pid"],row["preparation_pid"]),
            "observer is not fresh")
    if cut=="ledger-ahead":
        from pack_live_ack_cut_oracle import verify_ahead_observation
        verify_ahead_observation(observed,before,after,fixture,raw,suite)
    else:
        intent=cut=="before-append"
        require(verify(suite+("-intent-present" if intent else "-prepared-present"),
                       observed,before,after,fixture,raw)==
                ("INTENT_PACK_EXACT" if intent else "PREPARED_PACK_EXACT_REVIEW"),
                "wrong fresh live ACK observation")
    projected=project(original,path);witness(projected,observed,path,script)
    lifecycle=prove(projected,observed["pid"],observed["lease_fd"],path,script,observed["verifiers"])
    require(load("snapshot-"+label+".json")==observed["snapshots"],"live snapshot manifest differs")
    output_inventory(evidence,label,False)
    for n in before["members"]:
        physical=NAME if n=="pack.lab" else n
        want=(evidence/(physical_prefix+"-"+physical+".bin")).read_bytes()
        require((evidence/(label+"-"+n+".bin")).read_bytes()==want and all(
            (evidence/(f"snapshot-{label}-{p}-{n}.bin")).read_bytes()==want for p in ("first","second")),
            "fresh snapshot bytes differ")
    for phase in ("first","second"):
        p=label+"-"+phase;mark=load(p+"-ready.json");inv=load(p+"-fd-inventory.json")
        require(inv[str(mark["fd"])]==dict(inode=before["members"]["pack.lab"]["inode"],target=str(path/NAME)),
                "actual verifier candidate identity differs")
        norm={k:dict(v,target=str(path/"pack.lab") if v["target"]==str(path/NAME) else v["target"]) for k,v in inv.items()}
        def fields(suffix):
            return {k:v.strip() for k,v in (l.split(":",1) for l in
                    (evidence/(p+suffix)).read_text().splitlines() if ":" in l)}
        check_provenance(norm,mark,before,path,fields("-retained-pack-fdinfo.txt"),
                         fields("-pack-fdinfo.txt"),fields("-lease-fdinfo.txt"))
        require((evidence/(p+"-release.txt")).read_bytes()==b"verify\n","wrong verifier release")
    assert_no_children(evidence,mode+"-after-reader")
    require(not (path/"pack.lab").exists(),"candidate renamed")
    final=contend(path,evidence,mode+"-final","acquired")
    return observed,lifecycle,final


if __name__=="__main__":
    run_matrix(MODES,case,evidence_name="repository-integrated-pack-live-ack-evidence",
               qualification="integrated-pack-live-ack-only")
