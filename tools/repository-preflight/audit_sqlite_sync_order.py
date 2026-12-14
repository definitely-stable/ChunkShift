"""Replay the complete raw traces and standalone SQLite snapshots."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from audit_protected_ref_sqlite import inspect, canonical
from sqlite_sync_plan import plan, prediction, markers, MODES, COMMITS, QUALIFICATION, NONCLAIMS
from sqlite_sync_oracle import parse_trace, qualify, need


def audit(root, head):
    paths={p.relative_to(root).as_posix():p for p in root.rglob("*")
           if p.is_file() and p.name!="sha256.txt"}
    expected={"summary.json","cases.jsonl"}
    for mode in MODES:
        for label,_,_ in plan():
            expected.update("cases/"+mode.lower()+"-"+label+"/"+f
                            for f in ("before.db","after.db","stdout.txt","stderr.txt","syscalls.txt"))
    need(set(paths)==expected,"artifact population")
    need(all(p.stat().st_size<=2*1024*1024 for p in paths.values()),"artifact cap")
    manifest="".join(sha256(p.read_bytes()).hexdigest()+"  "+name+"\n" for name,p in sorted(paths.items()))
    need((root/"sha256.txt").read_bytes()==manifest.encode("ascii"),"manifest")
    summary=json.loads(paths["summary.json"].read_bytes())
    rows=[json.loads(line) for line in paths["cases.jsonl"].read_bytes().splitlines()]
    need(paths["summary.json"].read_bytes()==canonical(summary)+b"\n","summary canonical")
    need(paths["cases.jsonl"].read_bytes()==b"".join(canonical(r)+b"\n" for r in rows),"rows canonical")
    need(summary["commit"]==head and summary["qualification"]==QUALIFICATION and
         summary["system"]=="Linux" and summary["machine"] in ("x86_64","aarch64"),"identity")
    need(all(type(summary[k]) is type(v) and summary[k]==v for k,v in NONCLAIMS.items()),"summary nonclaims")
    need(len(rows)==28 and summary["rows"]==28 and summary["pairs"]==14 and summary["commits"]==12
         and summary["post_unlink_directory_syncs"]==6,"frozen counts")
    need(len(summary["sqlite_source_id"])>32 and summary["strace"].startswith("strace -- version")
         and len(summary["filesystem"]["filesystems"])==1,"runtime identity")
    paired={}
    i=0
    for mode in MODES:
        for label,setup,cmd in plan():
            row=rows[i]
            i+=1
            name=mode.lower()+"-"+label
            need(canonical([row["name"],row["mode"],row["label"],row["setup"],row["command"]])==
                 canonical([name,mode,label,setup,cmd]),"case identity")
            need(row["directory"].endswith("/"+name) and type(row["pid"]) is int and row["pid"]>0,
                 "trace identity")
            need(all(type(row[k]) is type(v) and row[k]==v for k,v in NONCLAIMS.items()),"row nonclaims")
            before,after,status=prediction(setup,cmd)
            expected_reply=dict(status=status,sqlite_error=None,error_stage=None,
                config=dict(journal_mode="delete",synchronous=2 if mode=="FULL" else 3,
                            foreign_keys=1,query_only=int(cmd["mode"]=="reconcile"),busy_timeout=10000))
            envelope=dict(reply=expected_reply,sqlite_source_id=summary["sqlite_source_id"])
            need(canonical(row["reply"])==canonical(envelope),"reply binding")
            need(canonical([row["before"],row["after"]])==canonical([before,after]),"oracle states")
            folder=root/"cases"/name
            need(inspect(folder/"before.db")==before and inspect(folder/"after.db")==after,"snapshot projection")
            committed=status in COMMITS
            if not committed:
                need((folder/"before.db").read_bytes()==(folder/"after.db").read_bytes(),"noncommit bytes")
            marks=markers(cmd,status)
            need((folder/"stdout.txt").read_bytes()==b"".join(("CS_MARK:"+p+"\n").encode("ascii") for p in marks)
                 +canonical(envelope)+b"\n","stdout binding")
            need((folder/"stderr.txt").read_bytes()==b"","stderr")
            events=parse_trace((folder/"syscalls.txt").read_text(encoding="ascii"),row["directory"])
            counts=qualify(events,mode,marks,committed,cmd)
            need(canonical([events,counts])==canonical([row["events"],row["counts"]]),"raw trace replay")
            signature=canonical([setup,cmd,before,after,status])
            if mode=="FULL":
                paired[label]=signature
            else:
                need(paired.pop(label)==signature,"paired logical result")
    need(not paired,"pair completion")
    print("Raw trace and snapshot replay PASS: 28 observations, 56 database images, 14 mode pairs")


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--output",required=True,type=Path)
    p.add_argument("--head",required=True)
    a=p.parse_args()
    audit(a.output,a.head)
