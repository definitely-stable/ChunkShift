"""Independent actual-image oracle for bounded lifecycle assembly."""
import hashlib
import json
from pathlib import Path
import struct
import sys
from audit_a1d import inspect, require

PHASE = "A1E1A_BOUNDED_ASSEMBLER_ONLY"
CHUNK = 16384
SCHEDULES = {"all": list(range(96)), "alternating-half": list(range(0,96,2)), "empty": []}
FIELDS = ("PhysicalBytes","PayloadBytes","MetadataBytes","Groups","LiveChunks","RetainedChunks",
          "LiveBytes","DeadRawBytes","CopiedGroups","CopiedBytes","RewrittenGroups","RewriteFetched",
          "RewriteDecoded","RewriteInput","OutputWriteBytes","SealReadBytes","TemporaryImages")
NEG = ("missing-key","duplicate-key","wrong-source-digest","existing-output")


def fixture(i):
    if i < 48:
        return bytes([i+1])*CHUNK
    return b"".join(hashlib.sha256(struct.pack("<ii",i,j)).digest() for j in range(CHUNK//32))


def main():
    root=Path(sys.argv[1])
    doc=json.loads((root/"result.json").read_text(encoding="utf-8"))
    require(doc["phase"]==PHASE,"phase")
    expected={(s,l,t,p) for s in ("sha256","blake3") for l in ("C1","C2","C3")
              for t in SCHEDULES for p in ("H","K")}
    require(len(doc["rows"])==len(expected)==36 and
            {(r["suite"],r["lane"],r["schedule"],r["policy"]) for r in doc["rows"]}==expected,"matrix")
    neg={s+"-"+l+":"+n for s in ("sha256","blake3") for l in ("C1","C2","C3") for n in NEG}
    require(len(doc["negatives"])==len(neg)==24 and set(doc["negatives"])==neg,"negative labels")
    names=set()
    reports=[]
    fixture_bytes=[fixture(i) for i in range(96)]
    for suite in ("sha256","blake3"):
        for lane in ("C1","C2","C3"):
            tag=suite+"-"+lane
            name=tag+"-source.cslab2"
            names.add(name)
            sm,sg,sk,sc=inspect(root/name,suite,lane)
            require([sc[k] for k in sk]==fixture_bytes and
                    (lane!="C1" or len(sg)==96),"source fixture")
            for row in doc["rows"]:
                if (row["suite"],row["lane"])!=(suite,lane):
                    continue
                schedule,policy=row["schedule"],row["policy"]
                indices=SCHEDULES[schedule]
                live={sk[i] for i in indices}
                require(row["source_sha256"]==sm["Sha256"],"source digest")
                file=tag+"-"+schedule+"-"+policy+".cslab2"
                if not live:
                    require(row["file"] is None and not (root/file).exists(),"empty destination")
                    actual={k:0 for k in FIELDS}
                    actual["ImageSha256"]=None
                else:
                    require(row["file"]==file and file not in names,"destination filename")
                    names.add(file)
                    dm,dg,dk,dc=inspect(root/file,suite,lane)
                    desired=[]
                    copied,rewritten=[],[]
                    for g in sg:
                        keys=[m[0] for m in g["members"]]
                        selected=[k for k in keys if k in live]
                        if not selected:
                            continue
                        copy=policy=="K" or selected==keys
                        desired.append((g,keys if copy else selected,copy))
                        (copied if copy else rewritten).append(g)
                    require(len(dg)==len(desired),"group count")
                    for d,(g,keys,copy) in zip(dg,desired):
                        require([m[0] for m in d["members"]]==keys,"retained group keys")
                        if copy:
                            require(all(d[k]==g[k] for k in ("encoded","raw","encoding","crc","members")),
                                    "original encoded group changed")
                    require(dk==[k for _,keys,_ in desired for k in keys] and all(dc[k]==sc[k] for k in dk)
                            and b"".join(dc[sk[i]] for i in indices)==b"".join(fixture_bytes[i] for i in indices),
                            "retained bytes or live restore")
                    actual=dict(PhysicalBytes=dm["Physical"],PayloadBytes=dm["Payload"],MetadataBytes=dm["Metadata"],
                        Groups=len(dg),LiveChunks=len(live),RetainedChunks=len(dk),LiveBytes=len(live)*CHUNK,
                        DeadRawBytes=dm["RawPayload"]-len(live)*CHUNK,CopiedGroups=len(copied),
                        CopiedBytes=sum(len(g["encoded"]) for g in copied),RewrittenGroups=len(rewritten),
                        RewriteFetched=sum(len(g["encoded"]) for g in rewritten),
                        RewriteDecoded=sum(g["raw"] for g in rewritten),
                        RewriteInput=sum(len(sc[k]) for g in rewritten for k,_,_ in g["members"] if k in live),
                        OutputWriteBytes=dm["Physical"]+64,SealReadBytes=dm["Physical"]-32,
                        TemporaryImages=0,ImageSha256=dm["Sha256"])
                    require(policy!="H" or actual["DeadRawBytes"]==0,"exact hybrid")
                    if lane=="C1":
                        require(actual["CopiedGroups"]==len(live)>32 and actual["RewrittenGroups"]==0,
                                "large copy plan")
                require(actual==row["result"],"independent movement ledger")
                reports.append(dict(suite=suite,lane=lane,schedule=schedule,policy=policy,result=actual))
    require(len(names)==30 and {p.name for p in root.glob("*.cslab2")}==names,"image inventory")
    (root/"audit.json").write_text(json.dumps(dict(phase=PHASE,rows=reports,images=30,
        empty_outputs=12,negative_labels=24),indent=2),encoding="utf-8")
    print("36 matched rows; 30 actual images; 12 empty outputs; 24 C# negative labels; >32 group copy verified")


if __name__=="__main__":
    main()
