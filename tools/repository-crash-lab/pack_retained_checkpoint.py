"""Reuse the qualified parked supervisor for a live retained-Pack boundary."""
import json
import os
from pathlib import Path
from integrated_crash_oracle import require
from private_anchor_io import inode
from pack_observation_oracle import verifier_receipt
from pack_lease_trace_oracle import SYSCALLS
from pack_native_eio_oracle import output_inventory
from reconciliation_second_snapshot import parked


def observe_parked(command,parent,evidence,label,images,fixture,before,suite,activate,cold):
    prefix=evidence/(label+"-trace")
    args=["strace","-ff","-ttt","-yy","-x","-s","4096","-qq",
          "-e","trace="+SYSCALLS,"-o",str(prefix),*command]
    def marker_check(m,path,files,pid,lease):
        require(type(pid) is int and pid>0 and type(lease) is int and lease>2 and
                type(m["pack_fd"]) is int and m["pack_fd"]>2 and m["pack_fd"]!=lease,
                "invalid retained checkpoint descriptors")
        first=label+"-first"
        row=json.loads((evidence/(first+".stdout")).read_text())
        ready=json.loads((evidence/(first+"-ready.json")).read_text())
        require((evidence/(first+".stderr")).read_bytes()==b"" and
                row["pid"]!=pid and row["fd"]==m["pack_fd"],"checkpoint verifier failed or aliased")
        verifier_receipt(ready,row,row["pid"],row["fd"],before["members"]["pack.lab"]["inode"],
                         row["mount"],files["pack.lab"],suite,fixture)
        require(m==dict(kind="verified-before-retained-read",pid=pid,lease_fd=lease,
                        pack_fd=row["fd"],verifier=row,authority="NONE"),
                "retained checkpoint marker differs")
    def held_check(m,stage):
        pid,fd,lease=m["pid"],m["pack_fd"],m["lease_fd"]
        proc=Path(f"/proc/{pid}/fd")
        pack=parent/"pack.lab"
        require(os.readlink(proc/str(fd))==str(pack) and
                list(inode((proc/str(fd)).stat()))==before["members"]["pack.lab"]["inode"]==
                list(inode(pack.stat())),"retained checkpoint inode differs")
        def fields(n):
            info=Path(f"/proc/{pid}/fdinfo/{n}").read_text()
            (evidence/(label+"-"+stage+("-pack" if n==fd else "-lease")+"-fdinfo.txt")).write_text(info)
            return {k:v.strip() for k,v in (l.split(":",1) for l in info.splitlines() if ":" in l)}
        p,l=fields(fd),fields(lease)
        flags=int(p["flags"],8)
        require(p["pos"]=="0" and flags&os.O_CLOEXEC and flags&os.O_ACCMODE==os.O_RDONLY and
                p["mnt_id"]==l["mnt_id"]==str(m["verifier"]["mount"]) and
                p["ino"]==str(before["members"]["pack.lab"]["inode"][1]) and
                l["ino"]==str(before["directory"]["inode"][1]),"retained checkpoint fdinfo differs")
        # No lease or Pack aliases in this parked observer's fd table.
        inventory={}
        for entry in proc.iterdir():
            inventory[entry.name]=dict(inode=list(inode(entry.stat())),target=os.readlink(entry))
        require([k for k,v in inventory.items() if v["inode"]==before["members"]["pack.lab"]["inode"]]==[str(fd)]
                and [k for k,v in inventory.items() if v["inode"]==before["directory"]["inode"]]==[str(lease)],
                "retained checkpoint alias")
        (evidence/(label+"-"+stage+"-fd-inventory.json")).write_text(json.dumps(inventory))
    code,out,err,line,barrier=parked(args,parent,evidence,label,images,activate,cold,
        marker_check=marker_check,emitted_check=output_inventory,held_check=held_check,
        retained_cache=True)
    (evidence/(label+".stdout")).write_text(out)
    (evidence/(label+".stderr")).write_text(err)
    traces={p.suffix[1:]:p.read_text() for p in evidence.glob(label+"-trace.*")}
    require(bool(traces),"missing independent checkpoint trace")
    return code,out,err,traces,dict(barrier,line=line)
