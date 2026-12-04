"""Reuse the qualified parked supervisor for a live retained-Pack boundary."""
import json
import os
from pathlib import Path
from integrated_crash_oracle import require
from private_anchor_io import inode,owned
from pack_retained_namespace_oracle import detached_capture
from pack_observation_oracle import verifier_receipt
from pack_lease_trace_oracle import SYSCALLS
from pack_native_eio_oracle import output_inventory,no_phase_verifier
from reconciliation_second_snapshot import parked
from pack_second_eio_oracle import check_marker as check_snapshot_marker


def observe_parked(command,parent,evidence,label,images,fixture,before,suite,activate,cold,*,second_snapshot=False,mutation_images=None,first_absent=False,retained_mutation=False,detached=False,cold_detached=None):
    require(type(detached) is bool and (not detached or (retained_mutation and callable(cold_detached)))
            and (detached or cold_detached is None),"invalid detached Pack boundary")
    require(type(retained_mutation) is bool and (not retained_mutation or
            (not second_snapshot and mutation_images is not None and not first_absent and
             set(images)=={"anchor.lab","intent.lab","pack.lab"} and
             (set(mutation_images)==set(images) or (detached and set(mutation_images)=={"anchor.lab","intent.lab"})))),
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
        detached_now=detached and stage=="release"
        if retained_mutation:
            if detached_now:
                require(member is None or member["inode"]!=before["members"]["pack.lab"]["inode"],
                        "detached pathname still refers to original")
            else:
                require(member is not None and member["inode"]==before["members"]["pack.lab"]["inode"],
                        "retained mutation replaced inode")
        if not second_snapshot:
            st=(proc/str(fd)).stat()
            require(os.readlink(proc/str(fd))==str(pack)+(" (deleted)" if detached_now else "") and
                    list(inode(st))==before["members"]["pack.lab"]["inode"] and
                    st.st_nlink==(0 if detached_now else 1),"retained checkpoint inode differs")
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
        if detached_now and member is not None:
            require(not any(v["inode"]==member["inode"] for v in inventory.values()),
                    "replacement Pack already open")
        if second_snapshot:
            identities=[m["inode"] for state in (before,current) for m in state["members"].values()]
            require(not any(v["inode"] in identities for v in inventory.values()),
                    "snapshot member descriptor still open")
        (evidence/(label+"-"+stage+"-fd-inventory.json")).write_text(json.dumps(inventory))
    def detached_cache(marker):
        # /proc link is intentionally followed ONLY for the owned, parked
        # tracee FD. Never follow the repository pathname for the old inode.
        proc=Path(f"/proc/{marker['pid']}/fd/{marker['pack_fd']}")
        require(os.readlink(proc)==str(parent/"pack.lab")+" (deleted)","old Pack not detached")
        with owned(os.open(proc,os.O_RDONLY|os.O_CLOEXEC|os.O_NONBLOCK)) as fd:
            receipt=detached_capture(fd,before["members"]["pack.lab"],images["pack.lab"],evidence,label)
            cache=cold_detached(fd,len(images["pack.lab"]))
            require(list(inode(os.fstat(fd)))==receipt["inode"] and os.fstat(fd).st_nlink==0,
                    "detached cache target changed")
        require(os.readlink(proc)==str(parent/"pack.lab")+" (deleted)" and
                list(inode(proc.stat()))==receipt["inode"],"original FD changed during cache check")
        return cache
    code,out,err,line,barrier=parked(args,parent,evidence,label,images,transition,cold,
        marker_check=marker_check,emitted_check=output_inventory,held_check=held_check,
        retained_cache=True,transition_key="active_table" if mutation_images is None else "mutation",
        after_images=mutation_images,pack_transition=mutation_images is not None,
        post_cache=detached_cache if detached else None)
    (evidence/(label+".stdout")).write_text(out)
    (evidence/(label+".stderr")).write_text(err)
    traces={p.suffix[1:]:p.read_text() for p in evidence.glob(label+"-trace.*")}
    require(bool(traces),"missing independent checkpoint trace")
    return code,out,err,traces,dict(barrier,line=line)
