"""Replay native source evidence, mount records, raw traces and clone images."""
import argparse
from pathlib import Path
from hashlib import sha256

from audit_sqlite_db_sync_eio import load,audit_case as db_case
from audit_sqlite_journal_sync_eio import audit_case as journal_case
from audit_protected_ref_sqlite import inspect
from sqlite_remount_oracle import (SOURCES,DB,J,SIZE,QUALIFICATION,NONCLAIMS,canonical,need,digest,
    extract,admission,prediction,phases,probes,mount_record,probe_result,image_result)


def audit_probe(folder,source,kind,binding,files,directory):
    row=load(folder/"result.json")
    need(type(row["pid"]) is int and row["pid"]>0 and row["directory"]==directory,"probe identity")
    reply,after,witness=probe_result((folder/"syscalls.txt").read_text(encoding="ascii"),
                                     directory,source,kind,binding,files)
    expected=dict(source=source,probe=kind,binding=binding,pid=row["pid"],directory=directory,
                  reply=reply,witness=witness,after={k:digest(v) for k,v in sorted(after.items())})
    envelope=dict(probe=kind,binding=binding,reply=reply)
    need(canonical(row)==canonical(expected) and
         (folder/"stdout.txt").read_bytes()==b"CS_REOPEN:entry\nCS_REOPEN:returned\n"+canonical(envelope)+b"\n" and
         (folder/"stderr.txt").read_bytes()==b"","probe result")
    names={"result.json","stdout.txt","stderr.txt","syscalls.txt"}|{"after-"+k for k in after}
    need(set(p.name for p in folder.iterdir())==names and
         all((folder/("after-"+k)).read_bytes()==v for k,v in after.items()),"probe file set")
    if kind=="recover":
        need(inspect(folder/("after-"+DB))==prediction()[0],"recovered SQL state")
    return after,row


def audit_source(folder,source,native):
    original=(native/"unmounted.img").read_bytes()
    expected=(native/("after.db" if source.endswith("-control") else "before.db")).read_bytes()
    files,origin=extract(source,original,expected,load(native/"armed.json"),
             (native/"final-db.fiemap").read_bytes() if source.startswith("journal-") else None)
    need(canonical(origin)==canonical(load(folder/"origin.json")),"origin")
    admission(origin,origin,files)
    need(set(p.name for p in folder.iterdir())=={"origin.json","results.json",*phases(source)},"source population")
    before=original
    rows=[]
    backing=None
    for phase in phases(source):
        stage=folder/phase
        m=load(stage/"mount.json")
        mount_record(m,phase)
        need(load(stage/"pre-unmount.json")==m,"mount changed")
        if backing is None:
            backing=m["backing"]
        need(m["backing"]==backing,"clone identity changed")
        directory=m["mountpoint"]+"/private"
        after_files=files
        observed=[]
        expected_names={"mount.json","pre-unmount.json","result.json","unmounted.img"}
        for kind,binding in probes(phase):
            label=kind+"-"+binding
            expected_names.add(label)
            after_files,row=audit_probe(stage/label,source,kind,binding,after_files,directory)
            observed.append(row)
        need(set(p.name for p in stage.iterdir())==expected_names,"phase population")
        after=(stage/"unmounted.img").read_bytes()
        final,witness=image_result(source,phase,before,after,files)
        need(final==after_files,"physical/observed file-set mismatch")
        result=dict(phase=phase,rows=observed,image=witness,cleanup=dict(unmounted=True,loop_detached=True))
        need(canonical(load(stage/"result.json"))==canonical(result),"phase replay")
        rows.append(result)
        before,files=after,final
    need(canonical(load(folder/"results.json"))==canonical(rows),"source replay")
    return rows


def audit(root,head):
    need(set(p.name for p in root.iterdir())=={"summary.json","results.json","sha256.txt","native-db","native-journal",*SOURCES},
         "root population")
    paths={p.relative_to(root).as_posix():p for p in root.rglob("*") if p.is_file() and p.name!="sha256.txt"}
    need(all(not p.is_symlink() and p.stat().st_size<=SIZE for p in paths.values()),"artifact cap/type")
    manifest="".join(sha256(p.read_bytes()).hexdigest()+"  "+n+"\n" for n,p in sorted(paths.items()))
    need((root/"sha256.txt").read_bytes()==manifest.encode("ascii"),"manifest")
    summary=load(root/"summary.json")
    need(summary["commit"]==head and summary["machine"] in ("x86_64","aarch64") and
         summary["qualification"]==QUALIFICATION and len(summary["sqlite_source_id"])>32,"identity")
    need(all(type(summary[k]) is type(v) and summary[k]==v for k,v in NONCLAIMS.items()),"nonclaims")
    for kind,case in (("db",db_case),("journal",journal_case)):
        native=root/("native-"+kind)
        need(set(p.name for p in native.iterdir())=={"control","fault","source-results.json"},"native source population")
        rows=[case(native/m,m) for m in ("control","fault")]
        need(canonical(rows)==canonical(load(native/"source-results.json")),"native replay")
    observed=[]
    backings=set()
    for source in SOURCES:
        kind,mode=source.split("-")
        source_folder=root/source
        backing=load(source_folder/"initial-ro"/"mount.json")["backing"]
        need(backing not in backings,"clone reused across source")
        backings.add(backing)
        observed.extend(audit_source(source_folder,source,root/("native-"+kind)/mode))
    need(len(observed)==6 and sum(len(r["rows"]) for r in observed)==11 and
         canonical(load(root/"results.json"))==canonical(observed),"experiment population")
    print("Clean image remount: native source / mount / trace / physical replay PASS")


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--output",required=True,type=Path)
    p.add_argument("--head",required=True)
    a=p.parse_args()
    audit(a.output,a.head)
