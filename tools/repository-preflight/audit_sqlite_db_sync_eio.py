"""Replay original trace, geometry and unmounted physical evidence."""
import argparse
import json
from hashlib import sha256
from pathlib import Path
import re

from audit_protected_ref_sqlite import inspect
from sqlite_db_sync_eio_oracle import (BLOCK,SIZE,COMMAND,PREFIX,QUALIFICATION,NONCLAIMS,
    canonical,need,extent,tables,prediction,trace_events,qualify,reply_expected,page_witness)


def load(path):
    raw=path.read_bytes()
    obj=json.loads(raw)
    need(raw==canonical(obj)+b"\n","canonical JSON "+path.name)
    return obj


def audit_case(folder,mode):
    fault=mode=="fault"
    armed=load(folder/"armed.json")
    need(set(armed)=={"mode","identity","uuid","path","pid","tracer","target","linear","active"}
         and armed["mode"]==mode and re.fullmatch(r"CHUNKSHIFT-SQLITE-EIO-[0-9a-f]{32}",armed["uuid"])
         and type(armed["pid"]) is int and armed["pid"]>0 and type(armed["tracer"]) is int
         and armed["tracer"]>0 and armed["pid"]!=armed["tracer"],"armed identity")
    path=Path(armed["path"])
    need(path.is_absolute() and path.name=="resource.db" and path.parent.name=="private" and
         path.parent.parent.name=="mount" and path.parent.parent.parent.name.startswith("chunkshift-sqlite-eio-"),
         "fixture path")
    target=armed["target"]
    for name in ("initial","parked","armed"):
        need(extent((folder/(name+".fiemap")).read_bytes())==target,"extent drift")
    linear,failed=tables(armed["identity"],target)
    need(armed["linear"]==linear and armed["active"]==(failed if fault else linear),"selective mapping")
    need(load(folder/"restored.json")==dict(table=linear,unmounted=True)
         and load(folder/"cleanup.json")==dict(unmounted=True,mapper_removed=True,loop_detached=True),"cleanup")
    status=(folder/"tracee.status").read_text()
    need(any(l.split()==["TracerPid:",str(armed["tracer"])] for l in status.splitlines()) and
         any(l.split()==["Pid:",str(armed["pid"])] for l in status.splitlines()),"tracee binding")
    for label in ("initial","active"):
        visible=(folder/(label+"-mount-options.txt")).read_text().strip().split(",")
        effective=(folder/(label+"-effective-options.txt")).read_text().splitlines()
        need("rw" in visible and "ro" not in visible and "commit=600" in visible and
             "errors=remount-ro" in effective and "rw" in effective and "commit=600" in effective and
             not any(x in effective for x in ("ro","emergency_ro","shutdown","errors=panic")),
             "mount policy")
    before,after=prediction()
    orig=(folder/"before.db").read_bytes()
    need(inspect(folder/"before.db")==before and (folder/"initial-page.bin").read_bytes()==orig[:BLOCK],
         "initial snapshot/page")
    updated=None
    if not fault:
        updated=(folder/"after.db").read_bytes()
        need(inspect(folder/"after.db")==after,"positive snapshot")
    else:
        need(not (folder/"after.db").exists(),"fault database must not be opened")
    image=folder/"unmounted.img"
    need(image.stat().st_size==SIZE,"image size")
    with image.open("rb") as stream:
        stream.seek(target)
        physical=stream.read(BLOCK)
    page_witness(orig,physical,updated,fault)
    parked=trace_events((folder/"parked.trace").read_text(encoding="ascii"),str(path.parent),mode,True)
    events=trace_events((folder/"syscalls.txt").read_text(encoding="ascii"),str(path.parent),mode)
    witness=qualify(events,parked,fault)
    reply=dict(command=COMMAND,reply=reply_expected(fault))
    phases=PREFIX+["released"]+([] if fault else ["after-commit"])+["returned"]
    need((folder/"stdout.txt").read_bytes()==b"".join(("CS_MARK:"+p+"\n").encode("ascii") for p in phases)
         +canonical(reply)+b"\n" and (folder/"stderr.txt").read_bytes()==b"","worker result")
    return dict(mode=mode,command=COMMAND,before=before,after=None if fault else after,
                reply=reply["reply"],witness=witness,target=target,
                page_sha256=sha256(physical).hexdigest(),cleanup="confirmed",**NONCLAIMS)


def audit(root,head):
    names={"summary.json","results.json"}
    common={"armed.json","restored.json","cleanup.json","tracee.status","before.db",
            "initial-page.bin","initial.fiemap","parked.fiemap","armed.fiemap",
            "initial-mount-options.txt","initial-effective-options.txt","active-mount-options.txt",
            "active-effective-options.txt","parked.trace","syscalls.txt","stdout.txt","stderr.txt","unmounted.img"}
    for mode in ("control","fault"):
        names.update(mode+"/"+n for n in common)
    names.add("control/after.db")
    paths={p.relative_to(root).as_posix():p for p in root.rglob("*") if p.is_file() and p.name!="sha256.txt"}
    need(set(paths)==names,"exact artifact population")
    manifest="".join(sha256(p.read_bytes()).hexdigest()+"  "+n+"\n" for n,p in sorted(paths.items()))
    need((root/"sha256.txt").read_bytes()==manifest.encode("ascii"),"manifest")
    summary=load(root/"summary.json")
    need(summary["commit"]==head and summary["machine"] in ("x86_64","aarch64")
         and summary["qualification"]==QUALIFICATION and summary["capacity"]==SIZE and summary["block"]==BLOCK
         and len(summary["sqlite_source_id"])>32 and summary["strace"].startswith("strace -- version"),"identity")
    need(all(type(summary[k]) is type(v) and summary[k]==v for k,v in NONCLAIMS.items()),"nonclaims")
    rows=[audit_case(root/m,m) for m in ("control","fault")]
    need(canonical(load(root/"results.json"))==canonical(rows),"replay")
    print("Native DB sync EIO capability: paired publication PASS; no recovery or durability claim")


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--output",required=True,type=Path)
    p.add_argument("--head",required=True)
    a=p.parse_args()
    audit(a.output,a.head)
