"""Reuse the qualified parked supervisor for a live retained-Pack boundary."""
import json
import os
from pathlib import Path
from integrated_crash_oracle import require
from private_anchor_io import inode
from pack_observation_oracle import verifier_receipt
from pack_lease_trace_oracle import SYSCALLS
from pack_native_eio_oracle import output_inventory,no_phase_verifier
from reconciliation_second_snapshot import parked
from pack_second_eio_oracle import check_marker as check_snapshot_marker


def observe_parked(command,parent,evidence,label,images,fixture,before,suite,activate,cold,*,second_snapshot=False,mutation_images=None,first_absent=False,retained_mutation=False):
    require(type(retained_mutation) is bool and (not retained_mutation or
            (not second_snapshot and mutation_images is not None and not first_absent and
             set(mutation_images)==set(images)=={"anchor.lab","intent.lab","pack.lab"})),
            "invalid retained mutation boundary")
    require(type(second_snapshot) is bool and type(first_absent) is bool and
            (mutation_images is None or second_snapshot or retained_mutation) and
            (not first_absent or (second_snapshot and mutation_images is not None and
                                  "pack.lab" not in images and "pack.lab" not in before["members"])),
            "invalid checkpoint boundary")
    changed=None
    def transition():
        nonlocal changed
        result=activate()
        if mutation_images is not None:
            changed=result["changed"]
        return result
    prefix=evidence/(label+"-trace")
    args=["strace","-ff","-ttt","-yy","-x","-s","4096","-qq",
          "-e","trace="+SYSCALLS,"-o",str(prefix),*command]
    def marker_check(m,path,files,pid,lease):
        require(type(pid) is int and pid>0 and type(lease) is int and lease>2,
                "invalid checkpoint descriptors")
        if not second_snapshot:
            require(type(m["pack_fd"]) is int and m["pack_fd"]>2 and m["pack_fd"]!=lease,
                    "invalid retained checkpoint descriptor")
        if first_absent:
            no_phase_verifier(evidence,label,"first")
            check_snapshot_marker(m,pid,lease,None,files,before)
            return
        first=label+"-first"
        row=json.loads((evidence/(first+".stdout")).read_text())
        ready=json.loads((evidence/(first+"-ready.json")).read_text())
        require((evidence/(first+".stderr")).read_bytes()==b"" and
                row["pid"]!=pid and row["fd"]!=lease and
                (second_snapshot or row["fd"]==m["pack_fd"]),"checkpoint verifier failed or aliased")
        verifier_receipt(ready,row,row["pid"],row["fd"],before["members"]["pack.lab"]["inode"],
                         row["mount"],files["pack.lab"],suite,fixture)
        if second_snapshot:
            check_snapshot_marker(m,pid,lease,row,files,before)
        else:
            require(m==dict(kind="verified-before-retained-read",pid=pid,lease_fd=lease,
                            pack_fd=row["fd"],verifier=row,authority="NONE"),
                    "retained checkpoint marker differs")
    def held_check(m,stage):
        pid,lease=m["pid"],m["lease_fd"]
        fd=None if first_absent else m["verifier"]["fd"] if second_snapshot else m["pack_fd"]
        proc=Path(f"/proc/{pid}/fd")
        pack=parent/"pack.lab"
        current=changed if stage=="release" and mutation_images is not None else before
        require(current is not None,"missing transition capture")
        member=current["members"].get("pack.lab")
        if member is None:
            require(not os.path.lexists(pack),"removed Pack reappeared")
        else:
            require(list(inode(pack.stat()))==member["inode"],"checkpoint Pack inode differs")
        if retained_mutation:
            require(member is not None and member["inode"]==before["members"]["pack.lab"]["inode"],
                    "retained mutation replaced inode")
        if not second_snapshot:
            require(os.readlink(proc/str(fd))==str(pack) and
                    list(inode((proc/str(fd)).stat()))==before["members"]["pack.lab"]["inode"],
                    "retained checkpoint inode differs")
        def fields(n):
            info=Path(f"/proc/{pid}/fdinfo/{n}").read_text()
            (evidence/(label+"-"+stage+("-pack" if n==fd else "-lease")+"-fdinfo.txt")).write_text(info)
            return {k:v.strip() for k,v in (l.split(":",1) for l in info.splitlines() if ":" in l)}
        l=fields(lease)
        require((first_absent or l["mnt_id"]==str(m["verifier"]["mount"])) and
                l["ino"]==str(before["directory"]["inode"][1]),"checkpoint lease fdinfo differs")
        if not second_snapshot:
            p=fields(fd)
            flags=int(p["flags"],8)
            require(p["pos"]=="0" and flags&os.O_CLOEXEC and flags&os.O_ACCMODE==os.O_RDONLY and
                    p["mnt_id"]==l["mnt_id"] and
                    p["ino"]==str(before["members"]["pack.lab"]["inode"][1]),
                    "retained checkpoint fdinfo differs")
        # No lease or Pack aliases in this parked observer's fd table.
        inventory={}
        for entry in proc.iterdir():
            inventory[entry.name]=dict(inode=list(inode(entry.stat())),target=os.readlink(entry))
        if not first_absent:
            require([k for k,v in inventory.items() if v["inode"]==before["members"]["pack.lab"]["inode"]]
                    ==([] if second_snapshot else [str(fd)]),"checkpoint Pack lifetime differs")
        require([k for k,v in inventory.items() if v["inode"]==before["directory"]["inode"]]==[str(lease)],
                "checkpoint lease lifetime differs")
        if second_snapshot:
            identities=[m["inode"] for state in (before,current) for m in state["members"].values()]
            require(not any(v["inode"] in identities for v in inventory.values()),
                    "snapshot member descriptor still open")
        (evidence/(label+"-"+stage+"-fd-inventory.json")).write_text(json.dumps(inventory))
    code,out,err,line,barrier=parked(args,parent,evidence,label,images,transition,cold,
        marker_check=marker_check,emitted_check=output_inventory,held_check=held_check,
        retained_cache=True,transition_key="active_table" if mutation_images is None else "mutation",
        after_images=mutation_images,pack_transition=mutation_images is not None)
    (evidence/(label+".stdout")).write_text(out)
    (evidence/(label+".stderr")).write_text(err)
    traces={p.suffix[1:]:p.read_text() for p in evidence.glob(label+"-trace.*")}
    require(bool(traces),"missing independent checkpoint trace")
    return code,out,err,traces,dict(barrier,line=line)
