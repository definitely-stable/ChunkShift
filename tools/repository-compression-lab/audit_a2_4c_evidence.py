"""External A2.4c sealed ledger audit; no measurement-driver import.

Run with trusted locks from the measured commit, not files from the ZIP.
Does not execute .NET, prove hardware execution independently, or decode
deleted real images. Optional --verify-binary runs the retained binary audit.
"""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import statistics
import struct
import zipfile

from audit_a2_1a_evidence import canonical, require, strict, sha, digest_ok, verify_pack, verify_sample

PHASE = "A2_4C_SYMMETRIC_CRC_PILOT_ONLY"
VARIANTS = ("C0", "C0H", "B1", "B2")
MODES = ("first", "warmed")
ORDERS = ((0,1,3,2),(1,2,0,3),(2,3,1,0),(3,0,2,1))
COMPARISONS = (("C0H","C0"),("B2","B1"),("B1","C0"),("B2","C0H"))
SUITES = ("sha256","blake3")
HOSTS = {"ubuntu-24.04":"sse42-x64","ubuntu-24.04-arm":"arm64-crc","windows-2025":"sse42-x64"}
PILOT_DIGEST = "e3f3202775411f5a202c4bdf172ccbadf70089e34f6f3a6f911c75b54a6a780b"
MIB = 1048576


def crc_table():
    out=[]
    for i in range(256):
        c=i
        for _ in range(8):
            c=(c>>1)^(0x82f63b78 if c&1 else 0)
        out.append(c)
    return out


def vector_oracle():
    # Directly advance each of the four states over each offset prefix.
    # Unlike the runner's linearity-based implementation, no seed shifts.
    table=crc_table()
    source=b"".join(hashlib.sha256(struct.pack("<i",i)).digest()
                    for i in range((262144+16+31)//32))[:262144+16]
    lengths=list(range(258))+[511,512,513,4095,4096,4097,65535,65536,65537,262143,262144]
    seeds=(0,0xffffffff,0x12345678,0x80000001)
    h=hashlib.sha256()
    cases=splits=0
    for offset in range(16):
        rows={}
        for seed in seeds:
            c=seed
            values={0:c}
            previous=0
            for n in lengths[1:]:
                for b in source[offset+previous:offset+n]:
                    c=table[(c^b)&255]^(c>>8)
                values[n]=c
                previous=n
            rows[seed]=values
        for n in lengths:
            for seed in seeds:
                h.update(struct.pack("<iiII",offset,n,seed,rows[seed][n]))
                cases+=1
                splits+=len({0,n//2,n})
    return dict(cases=cases,split_cases=splits,vectors_sha256=h.hexdigest())


def verify_selftest(read,kind,backend,oracle):
    prefix="selftest-"+kind+"/"
    row=strict(read(prefix+"result.json"))
    require(row["phase"]=="A2_4C_CRC_EQUIVALENCE" and row["backend"]==backend and
            all(type(row[k]) is type(v) and row[k]==v for k,v in oracle.items()),"CRC vectors/backend")
    labels={s+":"+t for s in SUITES for t in
            ("raw-read","raw-verify","raw-trailer","compressed-read","compressed-verify")}
    require(type(row["cancellation_cases"]) is int and row["cancellation_cases"]==4 and
            len(row["labels"])==10 and set(row["labels"])==labels,"negative/cancellation witnesses")
    require(len(row["images"])==2 and {i["suite"] for i in row["images"]}==set(SUITES),"selftest suites")
    names={prefix+"result.json"}
    encoded={}
    for image in row["images"]:
        s=image["suite"]
        for suffix,size,digest in ((".raw","raw_bytes","raw_sha256"),
                                   (".cslab2","compressed_bytes","compressed_sha256")):
            name=prefix+s+suffix
            body=read(name)
            require(type(image[size]) is int and len(body)==image[size] and
                    digest_ok(image[digest]) and sha(body)==image[digest],"selftest image identity")
            require(body[:8]==(b"CSRAWPK0" if suffix==".raw" else b"CSCLAB02"),"image magic")
            names.add(name)
        encoded[s]=image["compressed_sha256"]
    for ext in (".stdout",".stderr"):
        name=kind+".selftest"+ext
        require(not read(name).strip(),"selftest receipt")
        names.add(name)
    return names,encoded


def verify_variant(sample,variant,backend,report):
    row=sample["result"]
    lane="C0" if variant in ("C0","C0H") else "C1"
    require(sample["variant"]==variant and sample["lane"]==lane,"variant mapping")
    require(row["reuse_requested"] is True,"reader witness")
    scratch=0
    if report["images"][lane]["representation"]=="compressed":
        frames=report["stored_frames"]
        scratch=max(f["raw_bytes"] for f in frames)+max(
            (f["stored_bytes"] for f in frames if f["encoding"]==1),default=0)
    require(type(row["payload_scratch_bytes"]) is int and
            row["payload_scratch_bytes"]==scratch<=524288,"scratch witness")
    if variant in ("C0H","B2"):
        require(row.get("crc_backend")==backend,"accelerated backend witness")
    else:
        require("crc_backend" not in row,"portable schema")
    require("profile_phases" not in row and "timer_pair_ticks" not in row,"unprofiled schema")
    return lane


def stats(values):
    return dict(median=statistics.median(values),minimum=min(values),maximum=max(values)) if values else None


def summary_for(metrics,tag,mode):
    pairs=[]
    for block in range(4):
        values={v:metrics[tag,mode,block,v] for v in VARIANTS}
        ratios={}
        for a,b in COMPARISONS:
            ratios[a+"/"+b]={k:(values[a][k]/v if v>0 else None) for k,v in values[b].items()}
        pairs.append(dict(block=block,metrics=values,ratios=ratios))
    ratios={comp:{k:stats([p["ratios"][comp][k] for p in pairs if p["ratios"][comp][k] is not None])
                  for k in pairs[0]["ratios"][comp]} for comp in pairs[0]["ratios"]}
    return dict(tag=tag,mode=mode,n=4,pairs=pairs,ratios=ratios)


def identity(report):
    return canonical(dict(plan_sha256=report["plan_sha256"],stored_frames=report["stored_frames"],
        raw_bytes=report["raw_bytes"],candidate_bytes=report["candidate_bytes"],
        candidate_sha256=report["candidate_sha256"],random_order=report["random_order"],
        expected=report["expected"],chosen=report["images"]["C1"]["representation"]))


def verify_inventory(read,names):
    require(len(names)==len(set(names)) and len(names)<=1100,"archive names")
    for name in names:
        p=PurePosixPath(name)
        require(not p.is_absolute() and p.as_posix()==name and ".." not in p.parts and "\\" not in name,
                "unsafe name")
    seal=strict(read("complete.json"))
    require(set(seal["files"])==set(names)-{"complete.json"},"sealed inventory")
    for name,digest in seal["files"].items():
        require(digest_ok(digest) and sha(read(name))==digest,"sealed file "+name)
    return seal


def audit(read,names,source_bytes,pilot_bytes,head,run,attempt,host):
    seal=verify_inventory(read,names)
    source=strict(source_bytes)
    pilot=strict(pilot_bytes)
    manifest=strict(read("manifest.json"))
    backend=HOSTS[host]
    require(source["phase"]=="A2_1A_PREBUILT_SOURCE_LOCK_V1" and
            pilot["phase"]=="A2_4A_PILOT_IDENTITY_LOCK_V1" and
            pilot["canonical_sha256"]==canonical(pilot["packs"])==PILOT_DIGEST,"trusted locks")
    tags=list(source["packs"])
    require(len(tags)==14 and set(tags)==set(pilot["packs"]),"lock inventory")
    run_id=manifest["run_id"]
    require(manifest["phase"]==PHASE and manifest["head"]==head and manifest["host"]==host and
            manifest["source_lock_sha256"]==sha(source_bytes) and seal["run_id"]==run_id and
            re.fullmatch(r"REPO-COMP-001/RUN-\d{8}-"+re.escape(str(run)+str(attempt)+"-"+head[:12]+"-"+host),run_id),
            "run identity")
    require((seal["phase"],seal["packs"],seal["samples"],seal["random_requests"],
             seal["retained_images"],seal["crc_backend"])==(PHASE,14,448,114688,12,backend),"completion matrix")
    oracle=vector_oracle()
    require(strict(read("crc-vector-oracle.json"))==oracle,"independent CRC oracle")
    expected_names={"manifest.json","replay.json","prepared.json","samples.jsonl","summary.json",
                    "complete.json","crc-vector-oracle.json"}
    n1,encoded1=verify_selftest(read,"native",backend,oracle)
    n2,encoded2=verify_selftest(read,"disabled","portable",oracle)
    require(encoded1==encoded2,"selftest encoded equality")
    expected_names.update(n1|n2)
    traces=[f"{f}-{v}-{s}" for f in ("win-versioned","linux-versioned") for v in ("8.0.0","8.0.1")
            for s in SUITES]+[f"incompressible-half-{s}" for s in SUITES]
    for trace in traces:
        expected_names.update((trace+".stdout",trace+".stderr"))
        require(not read(trace+".stderr").strip() and len(read(trace+".stdout").splitlines())==1,"trace receipt")
        strict(read(trace+".stdout"))
    prepared=strict(read("prepared.json"))
    samples=[strict(line) for line in read("samples.jsonl").splitlines()]
    require(len(prepared)==14 and [r["tag"] for r in prepared]==tags and len(samples)==448,"sample inventory")
    metrics={}
    identities={}
    i=0
    for report in prepared:
        tag=report["tag"]
        suite=report["suite"]
        expected_names.update(tag+ext for ext in (".plan.json",".prepared.json",".prepare.stdout",".prepare.stderr"))
        require(strict(read(tag+".prepared.json"))==report and not read(tag+".prepare.stdout").strip() and
                not read(tag+".prepare.stderr").strip(),"prepare receipt")
        plan=strict(read(tag+".plan.json"))
        images,order,expected=verify_pack(plan,report,source["packs"][tag],tag)
        identities[tag]=identity(report)
        require(identities[tag]==pilot["packs"][tag],"accepted identity "+tag)
        for block,variant_order in enumerate(ORDERS):
            for mode in (MODES if block%2==0 else MODES[::-1]):
                for position,index in enumerate(variant_order):
                    variant=VARIANTS[index]
                    sample=samples[i]
                    i+=1
                    stem=f"{tag}-b{block}-{mode}-{variant}"
                    expected_names.update((stem+".stdout",stem+".stderr"))
                    require(not read(stem+".stderr").strip() and strict(read(stem+".stdout"))==sample["result"],
                            "sample receipt "+stem)
                    lane=verify_variant(sample,variant,backend,report)
                    metrics[tag,mode,block,variant]=verify_sample(sample,tag,suite,block,mode,position,lane,
                        images,order,expected)
        if tag.startswith("incompressible-half-"):
            for name,digest in (("source.raw",report["raw_sha256"]),("C1-source.cslab2",report["candidate_sha256"])):
                path="control-images/"+tag+"-"+name
                expected_names.add(path)
                require(sha(read(path))==digest,"fallback image identity")
    require(i==448 and canonical(identities)==PILOT_DIGEST and set(names)==expected_names,"complete inventory")
    conditions=[summary_for(metrics,t,m) for t in sorted(tags) for m in MODES]
    require(strict(read("summary.json"))==dict(phase=PHASE,decision="DEFER",conditions=conditions),"summary drift")
    return dict(phase="A2_4C_EXTERNAL_LEDGER_AUDIT_ONLY",head=head,run=str(run),attempt=str(attempt),host=host,
                crc_backend=backend,vector_oracle=oracle,packs=14,samples=448,random_requests=114688,
                retained_image_hashes=12,reported_negative_cases=20,reported_cancellation_cases=8,
                combined_sha256=canonical(identities),selftest_encoded_sha256=encoded1,
                binary_redecode=False,independent_hardware_execution=False,decision="DEFER")


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--zip",type=Path,required=True)
    p.add_argument("--sha256",required=True)
    p.add_argument("--source-lock",type=Path,required=True)
    p.add_argument("--pilot-lock",type=Path,required=True)
    p.add_argument("--head",required=True)
    p.add_argument("--run",required=True)
    p.add_argument("--attempt",required=True)
    p.add_argument("--host",choices=HOSTS,required=True)
    p.add_argument("--verify-binary",action="store_true",help="also decode retained images (Python 3.14)")
    a=p.parse_args()
    require(re.fullmatch(r"[0-9a-f]{40}",a.head) and a.run.isdecimal() and a.attempt.isdecimal(),"run arguments")
    require(digest_ok(a.sha256) and a.zip.stat().st_size<=128*MIB,"ZIP bound")
    with a.zip.open("rb") as f:
        require(hashlib.file_digest(f,"sha256").hexdigest()==a.sha256,"original ZIP digest")
    with zipfile.ZipFile(a.zip) as z:
        infos=z.infolist()
        require(len(infos)<=1100 and all(not i.is_dir() and i.file_size<=64*MIB for i in infos) and
                sum(i.file_size for i in infos)<=256*MIB,"uncompressed bound")
        require(z.testzip() is None,"ZIP CRC")
        result=audit(z.read,z.namelist(),a.source_lock.read_bytes(),a.pilot_lock.read_bytes(),
                     a.head,a.run,a.attempt,a.host)
        if a.verify_binary:
            from audit_a2_4c_binary import audit_retained
            binary=audit_retained(z.read)
            require(binary["selftest_encoded_sha256"]==result["selftest_encoded_sha256"],"binary/ledger identity")
            result["retained_binary_audit"]=binary
            result["binary_redecode"]=True
    print(json.dumps(result,sort_keys=True,indent=2))


if __name__=="__main__":
    main()
