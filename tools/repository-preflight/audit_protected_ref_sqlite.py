"""Independent replay of original evidence; no candidate or runner imports."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from protected_ref_plan import plan, evaluate, NONCLAIMS, QUALIFICATION
from resource_fencing_oracle import initial, invariant


def check(ok, message):
    if not ok:
        raise AssertionError(message)


def inspect(path):
    db=sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True, isolation_level=None)
    try:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        check(db.execute("PRAGMA integrity_check").fetchall()==[("ok",)], "snapshot integrity")
        check(db.execute("PRAGMA foreign_key_check").fetchall()==[], "snapshot foreign keys")
        rows=db.execute("SELECT epoch,owner,ref,revision FROM resource").fetchall()
        check(len(rows)==1,"snapshot singleton")
        e,o,r,v=rows[0]
        grants=[dict(epoch=x,owner=y,scope="repo/ref/main") for x,y in
                db.execute("SELECT epoch,owner FROM grants ORDER BY epoch")]
        prepared=[list(x) for x in db.execute("SELECT candidate,parent,revision FROM prepared ORDER BY candidate")]
        fields=("scope","owner","epoch","op","expected_ref","expected_revision","candidate")
        records=[dict(request=dict(zip(fields,x[:-1])),revision=x[-1]) for x in db.execute(
            "SELECT scope,owner,epoch,op,expected_ref,expected_revision,candidate,revision FROM operations ORDER BY revision")]
        state=dict(epoch=e,owner=o,ref=r,revision=v,grants=grants,prepared=prepared,records=records)
        invariant(state)
        return state
    finally:
        db.close()


def audit(root, head):
    files={p.relative_to(root).as_posix():p for p in root.rglob("*")
           if p.is_file() and p.name!="sha256.txt"}
    expected_manifest="".join(sha256(p.read_bytes()).hexdigest()+"  "+name+"\n"
                              for name,p in sorted(files.items()))
    check((root/"sha256.txt").read_bytes()==expected_manifest.encode("ascii"),"manifest")
    summary=json.loads((root/"summary.json").read_bytes())
    rows=[json.loads(line) for line in (root/"cases.jsonl").read_bytes().splitlines()]
    check(summary["commit"]==head and summary["qualification"]==QUALIFICATION,"identity")
    check(all(summary[k]==v for k,v in NONCLAIMS.items()),"summary nonclaims")
    used={"cases.jsonl","summary.json"}
    index=workers=kills=races=busy=0
    for scenario,specs in plan().items():
        state=initial()
        for number,spec in enumerate(specs):
            row=rows[index]
            index+=1
            check((row["scenario"],row["number"],row["spec"],row["before"])==
                  (scenario,number,spec,state),"population/before")
            check(all(row[k]==v for k,v in NONCLAIMS.items()),"row nonclaims")
            kind=spec["kind"]
            calls=row["calls"]
            check(len(calls)==(0 if kind=="not-dispatched" else len(spec["commands"])),"call count")
            statuses=[c["status"] for c in calls] or ["UNKNOWN"]
            check(row["statuses"]==statuses,"status projection")
            workers+=len(calls)
            kills+=kind=="kill"
            races+=kind=="race"
            busy+=kind=="busy"
            check(len({c["pid"] for c in calls})==len(calls) and all(c["pid"]>0 for c in calls),"process identity")
            for i,c in enumerate(calls):
                check("ready" in c["markers"],"ready marker")
                if kind=="kill":
                    check(c["reply"] is None and c["exitcode"]!=0 and
                          set(c["markers"])=={"ready",spec["phase"]},"kill proof")
                    continue
                reply=c["reply"]
                check(c["exitcode"]==0 and set(reply)=={"status","config","sqlite_error"} and
                      reply["status"]==c["status"],"reply")
                if kind=="invalid":
                    check(reply["config"] is None and reply["sqlite_error"] is None,"invalid admission")
                elif kind=="busy" and i==1:
                    check(reply["sqlite_error"] in ("SQLITE_BUSY","SQLITE_BUSY_RECOVERY"),"busy evidence")
                    # A zero-timeout open may encounter BUSY before configuration.
                    if reply["config"] is not None:
                        check(reply["config"]==dict(journal_mode="delete",synchronous=2,foreign_keys=1,
                                                     query_only=0,busy_timeout=0),"busy config")
                else:
                    check(reply["sqlite_error"] is None and reply["config"]==dict(
                        journal_mode="delete",synchronous=2,foreign_keys=1,
                        query_only=int(spec["commands"][i]["mode"]=="reconcile"),busy_timeout=10000),"config")
                check(set(c["markers"])==({"ready","locked"} if kind=="busy" and i==0 else {"ready"}),"markers")
            state=evaluate(state,spec,statuses)
            check(row["after"]==state,"oracle state")
            snapshot=row["snapshot"]
            prefix=scenario+"-"+str(number)
            check(snapshot["name"]==prefix+".db","snapshot name")
            def verify(item):
                name="databases/"+item["name"]
                check(name in files and name not in used,"artifact identity")
                path=files[name]
                data=path.read_bytes()
                check(item["bytes"]==len(data) and item["sha256"]==sha256(data).hexdigest(),"artifact digest")
                used.add(name)
                return path
            check(inspect(verify(snapshot))==state,"independent database projection")
            images=row["crash_image"]
            if kind=="kill":
                check([x["name"] for x in images] in ([prefix+".crash.db"],
                       [prefix+".crash.db",prefix+".crash.journal"]),"crash image population")
                for image in images:
                    verify(image)
            else:
                check(not images,"unexpected crash image")
    check(index==len(rows) and used==set(files),"complete population")
    check((summary["scenarios"],summary["rows"],summary["workers"],summary["kills"],
           summary["races"],summary["busy"])==(len(plan()),index,workers,kills,races,busy),"summary counts")
    print("Independent artifact replay PASS:",index,"observations,",workers,"workers,",kills,"cuts")


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--output",required=True,type=Path)
    p.add_argument("--head",required=True)
    a=p.parse_args()
    audit(a.output,a.head)
