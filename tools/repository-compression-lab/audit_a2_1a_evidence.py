"""Artifact-only A2.1a audit, independent of the pilot driver and native codecs.

Usage: python audit_a2_1a_evidence.py --zip ARTIFACT --sha256 DIGEST
        --lock a2-1a-source-lock.json --head SHA --run ID --attempt N --host LANE
Runner can use --directory instead. This verifies sealed ledgers, not deleted
real payloads, and cannot independently recreate their concatenated SHA256.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path, PurePosixPath
import re
import statistics
import struct
import zipfile

PHASE = "A2_1A_REAL_READ_PILOT_ONLY"
MODES = ("first", "warmed")
LANES = ("C0", "C1")
MIB = 1048576
COUNTERS = ("WallTicks", "CpuTicks", "AllocatedBytes", "Gen0", "Gen1", "Gen2")
MEMORY = ("WorkingSetBefore", "WorkingSetAfter", "ProcessPeakAfter")


def require(ok, why):
    if not ok:
        raise ValueError(why)


def sha(body):
    return hashlib.sha256(body).hexdigest()


def canonical(obj):
    return sha(json.dumps(obj,sort_keys=True,separators=(",",":")).encode())


def digest_ok(s):
    return type(s) is str and re.fullmatch(r"[0-9a-f]{64}",s) is not None


def strict(body):
    def pairs(items):
        result={}
        for k,v in items:
            require(k not in result,"duplicate JSON key")
            result[k]=v
        return result
    def constant(v):
        raise ValueError("nonfinite JSON constant "+v)
    return json.loads(body,object_pairs_hook=pairs,parse_constant=constant)


def extent_ok(v,lo,hi):
    return type(v) is int and lo<=v<=hi


def order_for(n):
    return [int.from_bytes(hashlib.sha256(struct.pack("<ii",20261202,i)).digest()[:4],"little")%n
            for i in range(256)]


def verify_pack(plan,report,locked,tag):
    frames=plan["Frames"]
    n=len(frames)
    require(0<n<=8192 and n==locked["chunks"] and canonical(plan)==locked["plan_sha256"] and
            report["plan_sha256"]==locked["plan_sha256"],"plan identity "+tag)
    require(report["tag"]==tag and report["suite"]==tag.rsplit("-",2)[-2],"pack identity")
    lengths=[f["Length"] for f in frames]
    keys=[f["Key"] for f in frames]
    require(len(set(keys))==n and all(digest_ok(k) for k in keys) and
            all(extent_ok(v,1,262144) for v in lengths),"frame inventory")
    raw=168+68*n+sum(lengths)
    require(raw==locked["raw_bytes"]==report["raw_bytes"]==plan["RawPhysicalBytes"] and
            sum(lengths)<=32*MIB and digest_ok(report["raw_sha256"]),"raw extent")
    vector=report["stored_frames"]
    require(len(vector)==n,"stored-frame count")
    stored=[]
    for i,(entry,key,length) in enumerate(zip(vector,keys,lengths)):
        require(set(entry)=={"ordinal","key","raw_bytes","stored_bytes","encoding"} and
                type(entry["ordinal"]) is int and entry["ordinal"]==i and entry["key"]==key and
                type(entry["raw_bytes"]) is int and entry["raw_bytes"]==length,"stored-frame identity")
        size=entry["stored_bytes"]; encoding=entry["encoding"]
        require(extent_ok(size,1,length) and type(encoding) is int and
                ((encoding==0 and size==length) or (encoding==1 and size<length)),"encoded frame extent")
        stored.append(size)
    candidate=168+100*n+sum(stored)
    require(candidate==locked["candidate_bytes"]==report["candidate_bytes"] and
            report["candidate_sha256"]==locked["candidate_sha256"] and digest_ok(report["candidate_sha256"]),
            "candidate identity")
    compressed=candidate<raw
    control=tag.startswith("incompressible-half-")
    require(compressed!=control,"fallback witness")
    if control:
        require(stored==lengths and all(f["encoding"]==0 for f in vector),"incompressible extent witness")
    raw_image=dict(file="source.raw",sha256=report["raw_sha256"],physical_bytes=raw,representation="raw")
    comp_image=dict(file="C1-source.cslab2",sha256=report["candidate_sha256"],
                    physical_bytes=candidate,representation="compressed")
    images={"C0":raw_image,"C1":comp_image if compressed else raw_image}
    require(report["images"]==images,"selected representation")
    order=order_for(n)
    require(report["random_order"]==order,"request schedule")
    expected={}
    for lane in LANES:
        physical=stored if images[lane]["representation"]=="compressed" else lengths
        expected[lane]={}
        for name,indices in (("random",order),("sequential",list(range(n)))):
            logical=sum(lengths[i] for i in indices)
            h=report["expected"][lane][name]["OutputSha256"]
            require(digest_ok(h),"restore digest syntax")
            row=dict(Count=len(indices),LogicalBytes=logical,FetchedBytes=sum(physical[i] for i in indices),
                     MaterializedRawBytes=logical,OutputSha256=h)
            require(report["expected"][lane][name]==row,"independent read extent "+tag+" "+lane+" "+name)
            expected[lane][name]=row
    for name in ("random","sequential"):
        require(expected["C0"][name]["OutputSha256"]==expected["C1"][name]["OutputSha256"],"matched restore digest")
    if control:
        source=b"".join(hashlib.sha256(struct.pack("<Q",i)).digest() for i in range(4*MIB//32))
        require(sha(source)==plan["SourceSha256"],"synthetic source")
        data=[]
        for f in frames:
            require(extent_ok(f["Offset"],0,len(source)-f["Length"]),"control offset")
            body=source[f["Offset"]:f["Offset"]+f["Length"]]
            require(sha(body)==f["Sha256"],"control slice")
            data.append(body)
        for name,indices in (("random",order),("sequential",list(range(n)))):
            h=hashlib.sha256()
            for i in indices:h.update(data[i])
            require(h.hexdigest()==expected["C0"][name]["OutputSha256"],"independent control restore")
    return images,order,expected


def quantile(values,p):
    return sorted(values)[math.ceil(len(values)*p)-1]


def verify_phase(p,name):
    require(p["Name"]==name and all(type(p[k]) is int and p[k]>=0 for k in COUNTERS) and
            all(type(p[k]) is int and p[k]>0 for k in MEMORY) and p["WallTicks"]>0,"phase "+name)


def verify_sample(sample,tag,suite,block,mode,position,lane,images,order,expected):
    require((sample["tag"],sample["suite"],sample["block"],sample["mode"],sample["position"],sample["lane"])==
            (tag,suite,block,mode,position,lane),"sample launch identity")
    row=sample["result"];image=images[lane]
    require((row["phase"],row["suite"],row["lane"],row["mode"],row["representation"])==
            (PHASE,suite,lane,mode,image["representation"]) and row["image_sha256"]==image["sha256"] and
            row["physical_bytes"]==image["physical_bytes"] and row["random_order"]==order,"sample image identity")
    freq=row["stopwatch_frequency"]
    require(type(freq) is int and freq>0 and type(row["stopwatch_high_resolution"]) is bool and
            type(row["pid"]) is int and row["pid"]>0,"clock identity")
    names=["qualify_open"]+(["warm_random","warm_sequential"] if mode=="warmed" else [])+[
        "random_cache_disabled","sequential_one_group_cache"]
    require([p["Name"] for p in row["phases"]]==names,"phase matrix")
    for p,name in zip(row["phases"],names):verify_phase(p,name)
    envelope=row["envelope"];verify_phase(envelope,"measured_envelope")
    require(all(envelope[k]>=sum(p[k] for p in row["phases"]) for k in COUNTERS),"phase envelope")
    checks=[("random","random",True),("sequential","sequential",False)]
    if mode=="warmed":checks.extend([("warm_random","random",False),("warm_sequential","sequential",False)])
    else:require(row["warm_random"] is None and row["warm_sequential"] is None,"unexpected warmup")
    for name,kind,timed in checks:
        read=row[name]; times=read["LatencyTicks"]
        require({k:v for k,v in read.items() if k!="LatencyTicks"}==expected[lane][kind] and
                len(times)==(256 if timed else 0) and all(type(t) is int and t>=0 for t in times),"read "+name)
    times=row["random"]["LatencyTicks"]
    require(sum(times)<=row["phases"][-2]["WallTicks"],"latency interval sum")
    latency={f"p{int(p*100)}_us":quantile(times,p)*1e6/freq for p in (.5,.95,.99)}
    require(sample["latency"]==latency,"latency quantile")
    metrics=dict(random_p95_us=latency["p95_us"],peak_mib=envelope["ProcessPeakAfter"]/MIB,
                 entry_working_set_mib=envelope["WorkingSetBefore"]/MIB,exit_working_set_mib=envelope["WorkingSetAfter"]/MIB)
    for p in row["phases"]:
        name=p["Name"]
        if name not in ("qualify_open","random_cache_disabled","sequential_one_group_cache"):continue
        metrics[name+"_wall_ms"]=p["WallTicks"]*1000/freq
        metrics[name+"_cpu_ms"]=p["CpuTicks"]/10000
        metrics[name+"_allocated_bytes"]=p["AllocatedBytes"]
    metrics["sequential_mib_s"]=row["sequential"]["LogicalBytes"]/MIB/(row["phases"][-1]["WallTicks"]/freq)
    return metrics


def paired_summary(metrics,tag,mode):
    pairs=[]
    for block in range(4):
        a,b=(metrics[(tag,mode,block,lane)] for lane in LANES)
        pairs.append(dict(block=block,C0=a,C1=b,ratios={k:(b[k]/a[k] if a[k]>0 else None) for k in a}))
    def stats(values):
        return dict(median=statistics.median(values),minimum=min(values),maximum=max(values)) if values else None
    return dict(tag=tag,mode=mode,n=4,pairs=pairs,
                ratios={k:stats([p["ratios"][k] for p in pairs if p["ratios"][k] is not None])
                        for k in pairs[0]["ratios"]})


def verify_seal(read,names):
    require(len(names)==len(set(names)) and len(names)<=600,"archive inventory")
    for name in names:
        p=PurePosixPath(name)
        require(not p.is_absolute() and p.as_posix()==name and ".." not in p.parts and "\\" not in name,
                "unsafe archive name")
    seal=strict(read("complete.json"))
    require(set(seal["files"])==set(names)-{"complete.json"},"sealed inventory")
    for name,h in seal["files"].items():
        require(digest_ok(h) and sha(read(name))==h,"sealed file "+name)
    return seal


def audit(read,names,lock_bytes,head,run,attempt,host):
    seal=verify_seal(read,names)
    lock=strict(lock_bytes);manifest=strict(read("manifest.json"))
    require(lock["phase"]=="A2_1A_PREBUILT_SOURCE_LOCK_V1" and len(lock["packs"])==14,"source lock")
    run_id=manifest["run_id"]
    require(manifest["phase"]==PHASE and manifest["head"]==head and manifest["host"]==host and
            manifest["source_lock_sha256"]==sha(lock_bytes) and seal["run_id"]==run_id and
            re.fullmatch(r"REPO-COMP-001/RUN-\d{8}-"+re.escape(str(run)+str(attempt)+"-"+head[:12]+"-"+host),run_id),
            "run identity")
    require((seal["phase"],seal["packs"],seal["samples"],seal["random_requests"],seal["retained_images"])==
            (PHASE,14,224,57344,4),"completion coverage")
    prepared=strict(read("prepared.json"))
    samples=[strict(line) for line in read("samples.jsonl").splitlines()]
    require(len(prepared)==14 and len(samples)==224 and {r["tag"] for r in prepared}==set(lock["packs"]),
            "pack/sample matrix")
    expected_names={"manifest.json","replay.json","prepared.json","samples.jsonl","summary.json","complete.json"}
    # Exact expected traces are independent of any order emitted by the driver.
    traces=[f"{f}-{v}-{s}" for f in ("win-versioned","linux-versioned") for v in ("8.0.0","8.0.1")
            for s in ("sha256","blake3")]+[f"incompressible-half-{s}" for s in ("sha256","blake3")]
    for trace in traces:
        expected_names.update((trace+".stdout",trace+".stderr"))
        require(not read(trace+".stderr").strip() and len(read(trace+".stdout").splitlines())==1,"trace receipt")
        strict(read(trace+".stdout"))
    # Reconstruct the frozen launch order instead of trusting prepared.json.
    tags=[f"{f}-{s}-p{i}" for f in ("win-versioned","linux-versioned") for s in ("sha256","blake3") for i in range(3)]
    # Family and suite order are bound by source driver constants; actual ordered pack
    # inventory may be explicitly chosen by the trusted lock, not the sample file.
    tags=list(lock["packs"])
    require([r["tag"] for r in prepared]==tags,"pack launch order")
    metrics={};identities={};sample_index=0
    for report in prepared:
        tag=report["tag"];suite=report["suite"]
        for ext in (".plan.json",".prepared.json",".prepare.stdout",".prepare.stderr"):
            expected_names.add(tag+ext)
        require(strict(read(tag+".prepared.json"))==report and not read(tag+".prepare.stderr").strip()
                and not read(tag+".prepare.stdout").strip(),"prepare receipt")
        plan=strict(read(tag+".plan.json"))
        images,order,expected=verify_pack(plan,report,lock["packs"][tag],tag)
        identities[tag]=canonical(dict(plan_sha256=report["plan_sha256"],stored_frames=report["stored_frames"],
            raw_bytes=report["raw_bytes"],candidate_bytes=report["candidate_bytes"],
            candidate_sha256=report["candidate_sha256"],random_order=order,expected=expected,
            chosen=images["C1"]["representation"]))
        for block in range(4):
            modes=MODES if block%2==0 else MODES[::-1]
            for mode in modes:
                lanes=LANES if block%2==0 else LANES[::-1]
                for position,lane in enumerate(lanes):
                    sample=samples[sample_index];sample_index+=1
                    stem=f"{tag}-b{block}-{mode}-{lane}"
                    expected_names.update((stem+".stdout",stem+".stderr"))
                    require(not read(stem+".stderr").strip() and strict(read(stem+".stdout"))==sample["result"],
                            "sample receipt "+stem)
                    metrics[(tag,mode,block,lane)]=verify_sample(sample,tag,suite,block,mode,position,lane,
                                                                images,order,expected)
        if tag.startswith("incompressible-half-"):
            for name,h in (("source.raw",report["raw_sha256"]),("C1-source.cslab2",report["candidate_sha256"])):
                path="control-images/"+tag+"-"+name
                expected_names.add(path)
                require(sha(read(path))==h,"retained control image")
    require(sample_index==224 and set(names)==expected_names,"complete expected inventory")
    summary=dict(phase=PHASE,decision="DEFER",conditions=[paired_summary(metrics,t,m)
                for t in sorted(tags) for m in MODES])
    require(strict(read("summary.json"))==summary,"paired summary drift")
    return dict(phase="A2_1A_ARTIFACT_LEDGER_AUDIT_ONLY",head=head,run=str(run),attempt=str(attempt),host=host,
                packs=14,samples=224,random_requests=57344,paired_conditions=28,
                deterministic_pack_sha256=identities,combined_sha256=canonical(identities),
                real_payload_redecoded=False,control_images_sha256_checked=4,decision="DEFER")


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    source=parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--directory",type=Path);source.add_argument("--zip",type=Path)
    parser.add_argument("--sha256");parser.add_argument("--lock",type=Path,required=True)
    parser.add_argument("--head",required=True);parser.add_argument("--run",required=True)
    parser.add_argument("--attempt",required=True);parser.add_argument("--host",required=True)
    args=parser.parse_args()
    require(re.fullmatch(r"[0-9a-f]{40}",args.head) and args.run.isdecimal() and args.attempt.isdecimal()
            and args.host in ("ubuntu-24.04","ubuntu-24.04-arm","windows-2025"),"expected identity")
    lock=args.lock.read_bytes()
    if args.zip:
        require(args.zip.stat().st_size<=128*MIB and digest_ok(args.sha256),"ZIP bound/digest")
        with args.zip.open("rb") as s:
            require(hashlib.file_digest(s,"sha256").hexdigest()==args.sha256,"original ZIP digest")
        with zipfile.ZipFile(args.zip) as z:
            infos=z.infolist()
            require(len(infos)<=600 and all(not i.is_dir() and i.file_size<=64*MIB for i in infos)
                    and sum(i.file_size for i in infos)<=256*MIB,"ZIP uncompressed bound")
            require(z.testzip() is None,"ZIP CRC")
            result=audit(z.read,z.namelist(),lock,args.head,args.run,args.attempt,args.host)
    else:
        root=args.directory
        files=[p for p in root.rglob("*") if p.is_file()]
        require(len(files)<=600 and all(not p.is_symlink() and p.stat().st_size<=64*MIB for p in files)
                and sum(p.stat().st_size for p in files)<=256*MIB,"directory bound")
        result=audit(lambda name:(root/name).read_bytes(),[p.relative_to(root).as_posix() for p in files],
                     lock,args.head,args.run,args.attempt,args.host)
    print(json.dumps(result,sort_keys=True,indent=2))


if __name__=="__main__":
    main()
