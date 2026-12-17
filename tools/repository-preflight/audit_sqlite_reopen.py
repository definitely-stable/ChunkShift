"""Independent replay of original native witnesses, extraction and reopen."""
import argparse
from pathlib import Path
from hashlib import sha256

from audit_sqlite_db_sync_eio import load,audit_case as db_case
from audit_sqlite_journal_sync_eio import audit_case as journal_case
from audit_protected_ref_sqlite import inspect
from sqlite_reopen_oracle import (SOURCES,DB,J,QUALIFICATION,NONCLAIMS,canonical,need,digest,
    extract,admission,expected_reply,io_trace,qualify_trace,prediction,
    negative_cases,cross_source_negatives)


def audit_probe(folder,source,kind,binding,files,origin):
    need(load(folder/"admission.json")==dict(origin=origin,probe=kind,binding=binding),"admission evidence")
    admission(origin,origin,files)
    row=load(folder/"result.json")
    need(type(row["pid"]) is int and row["pid"]>0 and
         Path(row["directory"]).is_absolute() and Path(row["directory"]).name.startswith("chunkshift-reopen-"),
         "probe identity")
    events=io_trace((folder/"syscalls.txt").read_text(encoding="ascii"),row["directory"],kind,binding,files[DB])
    witness=qualify_trace(events,kind,J in files)
    if kind=="recover":
        after={DB:files[DB]}
        reply=dict(kind="ENGINE_REOPEN",operations=0,config=dict(journal_mode="delete",
                   synchronous=2,foreign_keys=1,query_only=0,busy_timeout=10000))
        need(inspect(folder/("after-"+DB))==prediction()[0],"recovered SQL state")
    else:
        after=files
        reply=expected_reply(source,kind,binding)
    expected_names={"admission.json","result.json","stdout.txt","stderr.txt","syscalls.txt"}|{"after-"+k for k in after}
    need(set(p.name for p in folder.iterdir())==expected_names,"probe file population")
    need(all((folder/("after-"+k)).read_bytes()==v for k,v in after.items()),"after bytes")
    envelope=dict(probe=kind,binding=binding,reply=reply)
    need((folder/"stdout.txt").read_bytes()==b"CS_REOPEN:entry\nCS_REOPEN:returned\n"+canonical(envelope)+b"\n"
         and (folder/"stderr.txt").read_bytes()==b"","worker reply")
    expected=dict(source=source,probe=kind,binding=binding,pid=row["pid"],directory=row["directory"],
                  reply=reply,witness=witness,after={k:digest(v) for k,v in sorted(after.items())})
    need(canonical(row)==canonical(expected),"probe replay")
    return after,row


def audit(root,head):
    paths={p.relative_to(root).as_posix():p for p in root.rglob("*") if p.is_file() and p.name!="sha256.txt"}
    need(all(p.stat().st_size<=16*1024*1024 for p in paths.values()),"artifact size")
    manifest="".join(sha256(p.read_bytes()).hexdigest()+"  "+n+"\n" for n,p in sorted(paths.items()))
    need((root/"sha256.txt").read_bytes()==manifest.encode("ascii"),"manifest")
    need(set(p.name for p in root.iterdir())=={"summary.json","results.json","sha256.txt","native-db","native-journal",*SOURCES},
         "root population")
    summary=load(root/"summary.json")
    need(summary["commit"]==head and summary["machine"] in ("x86_64","aarch64")
         and summary["qualification"]==QUALIFICATION and len(summary["sqlite_source_id"])>32,"identity")
    need(all(type(summary[k]) is type(v) and summary[k]==v for k,v in NONCLAIMS.items()),"nonclaims")
    for kind,case in (("db",db_case),("journal",journal_case)):
        native=root/("native-"+kind)
        need(set(p.name for p in native.iterdir())=={"control","fault","source-results.json"},"native source population")
        rows=[case(native/m,m) for m in ("control","fault")]
        need(canonical(rows)==canonical(load(native/"source-results.json")),"native replay")
    rows=[]
    negatives=0
    admitted={}
    for label in SOURCES:
        kind,mode=label.split("-")
        native=root/("native-"+kind)/mode
        target=root/label
        expected=(native/("after.db" if mode=="control" else "before.db")).read_bytes()
        files,origin=extract(label,(native/"unmounted.img").read_bytes(),expected,load(native/"armed.json"),
             (native/"final-db.fiemap").read_bytes() if kind=="journal" else None)
        need(canonical(origin)==canonical(load(target/"origin.json")) and
             all((target/k).read_bytes()==v and (target/("debugfs-"+k)).read_bytes()==v
                 and (target/("debugfs-"+k+".log")).is_file() for k,v in files.items()),"source extraction")
        source_rows=[]
        for binding in ("exact","changed"):
            _,row=audit_probe(target/("ro-"+binding),label,"ro",binding,files,origin)
            source_rows.append(row)
        expected_names={"origin.json","results.json","ro-exact","ro-changed"}|set(files)|{
            "debugfs-"+k+s for k in files for s in ("",".log")}
        if label=="db-fault":
            recovered,row=audit_probe(target/"recover-exact",label,"recover","exact",files,origin)
            source_rows.append(row)
            derived=dict(origin,derived_from=digest(canonical(origin)),files={DB:dict(
                 sha256=digest(recovered[DB]),size=len(recovered[DB]),blocks=origin["files"][DB]["blocks"])})
            need(canonical(derived)==canonical(load(target/"recovered-origin.json")),"derived origin")
            for binding in ("exact","changed"):
                _,row=audit_probe(target/("recovered-"+binding),label,"recovered",binding,recovered,derived)
                source_rows.append(row)
            expected_names|={"recover-exact","recovered-exact","recovered-changed","recovered-origin.json"}
        rejected=negative_cases(origin,files)
        need(len(rejected)==(6 if J in files else 4) and set(p.name for p in target.iterdir())==expected_names and
             canonical(load(target/"results.json"))==canonical(dict(rows=source_rows,negative_rejections=rejected)),
             "source population")
        negatives+=len(rejected)
        rows.extend(source_rows)
        admitted[label]=(origin,files)
    cross=cross_source_negatives(*admitted["db-fault"],*admitted["db-control"],*admitted["journal-fault"])
    need(len(rows)==11 and negatives==18 and len(cross)==3 and canonical(load(root/"results.json"))==
         canonical(dict(rows=rows,negative_rejections=negatives+len(cross),cross_source=cross)),"experiment population")
    print("Native source replay / namespace extraction / 11 reopen probes PASS")


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--output",required=True,type=Path)
    p.add_argument("--head",required=True)
    a=p.parse_args()
    audit(a.output,a.head)
