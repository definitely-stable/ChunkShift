"""Replay actual journal framing, trace boundaries and all DB physical pages."""
import argparse
from hashlib import sha256
from pathlib import Path
import re

from audit_protected_ref_sqlite import inspect
from audit_sqlite_db_sync_eio import load
from sqlite_journal_sync_eio_oracle import (
    BLOCK,SIZE,COMMAND,PREFIX,QUALIFICATION,NONCLAIMS,canonical,need,extent,tables,
    prediction,db_offsets,extract_db,parked_records,qualify_journal,reply_expected,
    physical_witness,trace_events)


def inode(row):
    need(type(row) is dict and set(row)=={"device","inode","size"} and
         all(type(v) is int and v>0 for v in row.values()),"inode identity")


def audit_case(folder,mode):
    fault=mode=="fault"
    armed=load(folder/"armed.json")
    need(set(armed)=={"mode","identity","uuid","path","pid","tracer","db_fd","journal_fd",
                      "db","journal","target","linear","preflush","active"} and armed["mode"]==mode and
         re.fullmatch(r"CHUNKSHIFT-SQLITE-JOURNAL-EIO-[0-9a-f]{32}",armed["uuid"]) and
         all(type(armed[x]) is int and armed[x]>0 for x in ("pid","tracer","db_fd","journal_fd")) and
         armed["pid"]!=armed["tracer"] and armed["db_fd"]!=armed["journal_fd"],"armed identity")
    path=Path(armed["path"])
    need(path.is_absolute() and path.name=="resource.db" and path.parent.name=="private" and
         path.parent.parent.name=="mount" and path.parent.parent.parent.name.startswith("chunkshift-sqlite-eio-journal-"),
         "fixture path")
    inode(armed["db"])
    inode(armed["journal"])
    need(armed["db"]["device"]==armed["journal"]["device"] and armed["db"]["inode"]!=armed["journal"]["inode"],
         "separate file identity")
    target=armed["target"]
    for phase in ("parked","armed"):
        need(extent((folder/(phase+"-journal.fiemap")).read_bytes())==target,"journal extent drift")
    linear,failed=tables(armed["identity"],target)
    need(armed["linear"]==armed["preflush"]==linear and armed["active"]==(failed if fault else linear),
         "preflush/selected mapping")
    need(load(folder/"restored.json")==dict(table=linear,unmounted=True) and
         load(folder/"cleanup.json")==dict(unmounted=True,mapper_removed=True,loop_detached=True),"cleanup")
    status=(folder/"tracee.status").read_text()
    need(any(l.split()==["TracerPid:",str(armed["tracer"])] for l in status.splitlines()) and
         any(l.split()==["Pid:",str(armed["pid"])] for l in status.splitlines()),"tracee binding")
    for label in ("initial","active"):
        visible=(folder/(label+"-mount-options.txt")).read_text().strip().split(",")
        effective=(folder/(label+"-effective-options.txt")).read_text().splitlines()
        need("rw" in visible and "ro" not in visible and "commit=600" in visible and
             "errors=remount-ro" in effective and "rw" in effective and "commit=600" in effective and
             "barrier" in effective and "data=ordered" in effective and
             not any(x in effective for x in ("ro","emergency_ro","shutdown","errors=panic","discard","nobarrier")),
             "mount policy")
    before,after=prediction()
    original=(folder/"before.db").read_bytes()
    need(len(original)==armed["db"]["size"] and inspect(folder/"before.db")==before,"initial DB snapshot")
    journal=(folder/"parked-journal.bin").read_bytes()
    need(len(journal)==armed["journal"]["size"],"journal inode size")
    parked_records(journal,original)
    maps=[db_offsets((folder/(phase+"-db.fiemap")).read_bytes(),len(original))
          for phase in ("initial","parked","armed","final")]
    need(all(m==maps[0] for m in maps) and target not in maps[0],"DB map drift/overlap")
    need(extract_db((folder/"initial.img").read_bytes(),maps[0])==original,"initial full physical DB")
    final=load(folder/"final.json")
    need(set(final)=={"db","journal","unmount_options"} and final["db"]==armed["db"] and
         type(final["unmount_options"]) is list and
         (("ro" in final["unmount_options"]) != ("rw" in final["unmount_options"])),"final identity/unmount")
    if final["journal"] is not None:
        inode(final["journal"])
        need(final["journal"]["device"]==armed["journal"]["device"] and
             final["journal"]["inode"]==armed["journal"]["inode"],"final journal inode")
    updated=None
    if not fault:
        updated=(folder/"after.db").read_bytes()
        need(inspect(folder/"after.db")==after and final["journal"] is None,"positive snapshot")
    else:
        need(not (folder/"after.db").exists(),"no fault SQLite open")
    raw=(folder/"syscalls.txt").read_text(encoding="ascii")
    park=(folder/"parked.trace").read_text(encoding="ascii")
    events=trace_events(park,str(path.parent),mode,True)
    need(next(e[2] for e in events if e[:2]==["open","db"])==armed["db_fd"] and
         next(e[2] for e in events if e[:2]==["open","journal"])==armed["journal_fd"],"armed FD binding")
    witness=qualify_journal(raw,park,str(path.parent),mode,journal,original)
    physical=physical_witness((folder/"unmounted.img").read_bytes(),maps[0],target,journal,original,updated,fault)
    reply=dict(command=COMMAND,reply=reply_expected(fault))
    phases=PREFIX+["released"]+([] if fault else ["after-commit"])+["returned"]
    need((folder/"stdout.txt").read_bytes()==b"".join(("CS_MARK:"+p+"\n").encode("ascii") for p in phases)
         +canonical(reply)+b"\n" and (folder/"stderr.txt").read_bytes()==b"","worker result")
    return dict(mode=mode,command=COMMAND,before=before,after=None if fault else after,
                reply=reply["reply"],witness=witness,target=target,physical=physical,
                final_journal_present=final["journal"] is not None,cleanup="confirmed",**NONCLAIMS)


def audit(root,head):
    names={"summary.json","results.json"}
    common={"armed.json","restored.json","cleanup.json","tracee.status","before.db",
            "initial-db.fiemap","parked-db.fiemap","armed-db.fiemap","final-db.fiemap",
            "parked-journal.fiemap","armed-journal.fiemap","parked-journal.bin",
            "initial-mount-options.txt","initial-effective-options.txt","active-mount-options.txt",
            "active-effective-options.txt","parked.trace","syscalls.txt","stdout.txt","stderr.txt",
            "initial.img","unmounted.img","final.json"}
    for mode in ("control","fault"):
        names.update(mode+"/"+n for n in common)
    names.add("control/after.db")
    paths={p.relative_to(root).as_posix():p for p in root.rglob("*") if p.is_file() and p.name!="sha256.txt"}
    need(set(paths)==names,"exact artifact population")
    need(all(p.stat().st_size<=SIZE for p in paths.values()),"artifact size cap")
    manifest="".join(sha256(p.read_bytes()).hexdigest()+"  "+n+"\n" for n,p in sorted(paths.items()))
    need((root/"sha256.txt").read_bytes()==manifest.encode("ascii"),"manifest")
    summary=load(root/"summary.json")
    need(summary["commit"]==head and summary["machine"] in ("x86_64","aarch64")
         and summary["qualification"]==QUALIFICATION and summary["capacity"]==SIZE and summary["block"]==BLOCK
         and len(summary["sqlite_source_id"])>32 and summary["strace"].startswith("strace -- version"),"identity")
    need(all(type(summary[k]) is type(v) and summary[k]==v for k,v in NONCLAIMS.items()),"nonclaims")
    rows=[audit_case(root/m,m) for m in ("control","fault")]
    need(canonical(load(root/"results.json"))==canonical(rows),"replay")
    print("Preflushed SQLite journal header sync EIO: paired publication PASS; no recovery/durability claim")


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--output",required=True,type=Path)
    p.add_argument("--head",required=True)
    a=p.parse_args()
    audit(a.output,a.head)
