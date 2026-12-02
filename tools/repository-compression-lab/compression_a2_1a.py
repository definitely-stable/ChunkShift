"""Hosted prebuilt real-pack read pilot. No production timing acceptance."""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import statistics
import struct
import subprocess
import sys

from compression_a1e1b import (FAMILIES, VERSIONS, SUITES, split_versions,
    run_trace, reachability, plans, control_source, canonical)
from compression_a0 import LAB, ROOT, INGEST, PROJECT, DLL, prepare, digest, require
from compression_a1b import strict_json
from audit_a1e1b import raw_image, source_bytes
from audit_a1d import inspect
from compression_a2_calibration import validate_phase, nearest_rank

PHASE="A2_1A_REAL_READ_PILOT_ONLY"
MODES=("first","warmed")
LANES=("C0","C1")
BLOCKS=4
REQUESTS=256


def schedule(count):
    require(0<count<=8192,"schedule extent")
    return [int.from_bytes(hashlib.sha256(struct.pack("<ii",20261202,i)).digest()[:4],"little")%count
            for i in range(REQUESTS)]


def launch_order():
    for block in range(BLOCKS):
        modes=MODES if block%2==0 else MODES[::-1]
        for mode in modes:
            lanes=LANES if block%2==0 else LANES[::-1]
            for position,lane in enumerate(lanes):
                yield block,mode,position,lane


def expected_reads(keys,data,stored,order):
    h=hashlib.sha256()
    for i in order:h.update(data[keys[i]])
    logical=sum(len(data[keys[i]]) for i in order)
    return dict(Count=len(order),LogicalBytes=logical,FetchedBytes=sum(stored[keys[i]] for i in order),
                MaterializedRawBytes=logical,OutputSha256=h.hexdigest())


def check_read(row,expected,timed):
    require({k:v for k,v in row.items() if k!="LatencyTicks"}==expected,"logical/read ledger")
    values=row["LatencyTicks"]
    require(len(values)==(REQUESTS if timed else 0) and all(type(t) is int and t>=0 for t in values),
            "latency vector")


def check_sample(row,suite,lane,mode,image,order,expected):
    require((row["phase"],row["suite"],row["lane"],row["mode"],row["representation"])==
            (PHASE,suite,lane,mode,image["representation"]),"condition identity")
    require(row["image_sha256"]==image["sha256"] and row["physical_bytes"]==image["physical_bytes"]
            and row["random_order"]==order,"selected image or request drift")
    require(type(row["stopwatch_frequency"]) is int and row["stopwatch_frequency"]>0
            and type(row["stopwatch_high_resolution"]) is bool and type(row["pid"]) is int and row["pid"]>0,
            "clock/process identity")
    names=["qualify_open"]+(["warm_random","warm_sequential"] if mode=="warmed" else [])+[
        "random_cache_disabled","sequential_one_group_cache"]
    require([p["Name"] for p in row["phases"]]==names,"phase order")
    for p,n in zip(row["phases"],names):
        validate_phase(p,n)
        require(p["WallTicks"]>0,"empty measured phase")
    validate_phase(row["envelope"],"measured_envelope")
    for f in ("WallTicks","CpuTicks","AllocatedBytes","Gen0","Gen1","Gen2"):
        require(row["envelope"][f]>=sum(p[f] for p in row["phases"]),"envelope "+f)
    check_read(row["random"],expected["random"],True)
    check_read(row["sequential"],expected["sequential"],False)
    require(sum(row["random"]["LatencyTicks"])<=row["phases"][-2]["WallTicks"],"latency interval sum")
    if mode=="warmed":
        check_read(row["warm_random"],expected["random"],False)
        check_read(row["warm_sequential"],expected["sequential"],False)
    else:
        require(row["warm_random"] is None and row["warm_sequential"] is None,"unexpected warmup")
    return {f"p{int(p*100)}_us":nearest_rank(row["random"]["LatencyTicks"],p)*1e6/row["stopwatch_frequency"]
            for p in (.5,.95,.99)}


def run_child(args,stdout,stderr,timeout):
    child=subprocess.run(["dotnet",str(DLL),*args],cwd=ROOT,capture_output=True,text=True,timeout=timeout)
    stdout.write_text(child.stdout,encoding="utf-8")
    stderr.write_text(child.stderr,encoding="utf-8")
    require(child.returncode==0 and not child.stderr.strip(),"child "+stdout.name)
    return child.stdout


def prepare_pack(tag,suite,plan,source,root,evidence,locked):
    path=evidence/(tag+".plan.json")
    path.write_text(json.dumps(plan,indent=2),encoding="utf-8")
    require(canonical(plan)==locked["plan_sha256"] and len(plan["Frames"])==locked["chunks"],"locked plan")
    run_child(["--compression-a2-real-prepare",suite,str(path),str(source["path"]),str(root)],
              evidence/(tag+".prepare.stdout"),evidence/(tag+".prepare.stderr"),300)
    data=source_bytes(plan,source["path"]);keys=list(data)
    raw,rk,rd,rh=raw_image(root/"source.raw",suite)
    require(raw==locked["raw_bytes"]==plan["RawPhysicalBytes"] and rk==keys and rd==data,"raw source oracle")
    del rd
    comp,groups,ck,cd=inspect(root/"C1-source.cslab2",suite,"C1")
    require(ck==keys and cd==data and comp["Physical"]==locked["candidate_bytes"] and
            comp["Sha256"]==locked["candidate_sha256"] and len(groups)==len(keys),"locked C1 source oracle")
    require([[m[0] for m in g["members"]] for g in groups]==[[k] for k in keys],"C1 group geometry")
    del cd
    chosen=comp["Physical"]<raw
    images={"C0":dict(file="source.raw",sha256=rh,physical_bytes=raw,representation="raw"),
            "C1":dict(file="C1-source.cslab2",sha256=comp["Sha256"],physical_bytes=comp["Physical"],
                      representation="compressed") if chosen else
                 dict(file="source.raw",sha256=rh,physical_bytes=raw,representation="raw")}
    require(chosen==not_control(tag),"real/compressible selection or control fallback")
    order=schedule(len(keys))
    raw_stored={k:len(data[k]) for k in keys}
    comp_stored={g["members"][0][0]:len(g["encoded"]) for g in groups}
    expected={}
    for lane,image in images.items():
        stored=comp_stored if image["representation"]=="compressed" else raw_stored
        expected[lane]=dict(random=expected_reads(keys,data,stored,order),
                            sequential=expected_reads(keys,data,stored,list(range(len(keys)))))
    # Retain exact ordinal-aligned encoded geometry after the real images
    # are deleted. This enables independent artifact-only read accounting.
    stored_frames=[dict(ordinal=i,key=k,raw_bytes=len(data[k]),stored_bytes=len(g["encoded"]),
                        encoding=g["encoding"]) for i,(k,g) in enumerate(zip(keys,groups))]
    require(len(stored_frames)==len(keys) and
            sum(f["stored_bytes"] for f in stored_frames)+168+100*len(keys)==comp["Physical"],
            "encoded extent ledger")
    report=dict(tag=tag,suite=suite,plan_sha256=canonical(plan),raw_sha256=rh,
        stored_frames=stored_frames,
        candidate_sha256=comp["Sha256"],raw_bytes=raw,candidate_bytes=comp["Physical"],
        images=images,random_order=order,expected=expected)
    (evidence/(tag+".prepared.json")).write_text(json.dumps(report,indent=2),encoding="utf-8")
    return report


def not_control(tag):
    return not tag.startswith("incompressible-half-")


def metrics(sample):
    row=sample["result"]
    freq=row["stopwatch_frequency"]
    p={v["Name"]:v for v in row["phases"]}
    out=dict(random_p95_us=sample["latency"]["p95_us"],peak_mib=row["envelope"]["ProcessPeakAfter"]/1048576,
             entry_working_set_mib=row["envelope"]["WorkingSetBefore"]/1048576,
             exit_working_set_mib=row["envelope"]["WorkingSetAfter"]/1048576)
    for name in ("qualify_open","random_cache_disabled","sequential_one_group_cache"):
        v=p[name]
        out[name+"_wall_ms"]=v["WallTicks"]*1000/freq
        out[name+"_cpu_ms"]=v["CpuTicks"]/10000
        out[name+"_allocated_bytes"]=v["AllocatedBytes"]
    out["sequential_mib_s"]=row["sequential"]["LogicalBytes"]/1048576/(p["sequential_one_group_cache"]["WallTicks"]/freq)
    return out


def summarize(samples):
    result=[]
    tags=sorted({s["tag"] for s in samples})
    for tag in tags:
        for mode in MODES:
            pairs=[]
            for block in range(BLOCKS):
                pair=[s for s in samples if (s["tag"],s["mode"],s["block"])==(tag,mode,block)]
                require(len(pair)==2 and {s["lane"] for s in pair}==set(LANES),"missing paired block")
                a,b=(metrics(next(s for s in pair if s["lane"]==lane)) for lane in LANES)
                pairs.append(dict(block=block,C0=a,C1=b,ratios={k:(b[k]/a[k] if a[k]>0 else None) for k in a}))
            def summarize_values(v):
                return dict(median=statistics.median(v),minimum=min(v),maximum=max(v)) if v else None
            result.append(dict(tag=tag,mode=mode,n=BLOCKS,pairs=pairs,
                ratios={k:summarize_values([p["ratios"][k] for p in pairs if p["ratios"][k] is not None])
                        for k in pairs[0]["ratios"]}))
    return result


def main():
    require(os.getenv("GITHUB_ACTIONS")=="true","hosted only")
    output=Path(sys.argv[1]).resolve();host=sys.argv[2];machine=platform.machine().lower()
    require(output!=ROOT and ROOT not in output.parents,"external output")
    require((host=="windows-2025" and platform.system()=="Windows" and machine in ("amd64","x86_64")) or
            (host=="ubuntu-24.04" and platform.system()=="Linux" and machine=="x86_64") or
            (host=="ubuntu-24.04-arm" and platform.system()=="Linux" and machine in ("aarch64","arm64")),"host identity")
    def git(*args):return subprocess.check_output(["git",*args],cwd=ROOT,text=True).strip()
    require(not git("status","--porcelain"),"dirty checkout")
    output.mkdir(parents=True,exist_ok=False)
    evidence=output/"evidence";evidence.mkdir()
    private=output/"private";private.mkdir()
    target=output/"versions";target.mkdir()
    retained=evidence/"control-images";retained.mkdir()
    head=git("rev-parse","HEAD");now=dt.datetime.now(dt.timezone.utc)
    run_id=f"REPO-COMP-001/RUN-{now:%Y%m%d}-{os.environ['GITHUB_RUN_ID']}{os.environ['GITHUB_RUN_ATTEMPT']}-{head[:12]}-{host}"
    lock_path=LAB/"a2-1a-source-lock.json"
    lock=strict_json(lock_path.read_text(encoding="utf-8"))
    require(lock["phase"]=="A2_1A_PREBUILT_SOURCE_LOCK_V1" and len(lock["packs"])==14,"source lock")
    source_lock=INGEST/"holdout-lock.json"
    files=[p for p in LAB.iterdir() if p.is_file()]+[source_lock,INGEST/"prepare_holdout.py",ROOT/"global.json",
        ROOT/"Directory.Packages.props",ROOT/"docs/benchmarks/REPO-COMP-001-A2-1A-PROTOCOL.md",
        ROOT/".github/workflows/repository-compression-a2-1a.yml"]
    cpuinfo=Path("/proc/cpuinfo")
    cpu=(next((l.split(":",1)[1].strip() for l in cpuinfo.read_text().splitlines() if l.startswith("model name")),
          platform.processor()) if cpuinfo.is_file() else os.getenv("PROCESSOR_IDENTIFIER",platform.processor()))
    manifest=dict(phase=PHASE,head=head,run_id=run_id,host=host,os=platform.platform(),arch=machine,cpu=cpu,
        logical_cpus=os.cpu_count(),runtime=subprocess.check_output(["dotnet","--info"],text=True),
        python=platform.python_version(),started_utc=now.isoformat(),source_lock_sha256=digest(lock_path),
        jit_environment={k:v for k,v in os.environ.items() if k.startswith(("DOTNET_","COMPlus_"))},
        fingerprints={p.relative_to(ROOT).as_posix():digest(p) for p in files})
    (evidence/"manifest.json").write_text(json.dumps(manifest,indent=2),encoding="utf-8")
    subprocess.run(["dotnet","build",str(PROJECT),"-c","Release"],cwd=ROOT,check=True)
    sources=output/"sources";prepare(sources,strict_json(source_lock.read_text(encoding="utf-8")))
    replay=strict_json((sources/"holdout-preflight.json").read_text(encoding="utf-8"))
    shutil.copyfile(sources/"holdout-preflight.json",evidence/"replay.json")
    inputs=[]
    for family,rid in FAMILIES.items():
        versions=split_versions(sources,replay,family,rid,target)
        for suite in SUITES:
            traces={};seen={}
            for v in VERSIONS:
                traces[v],seen[v]=run_trace(f"{family}-{v}-{suite}",suite,versions[v],evidence,private,True)
            _,live=reachability(seen[VERSIONS[0]],seen[VERSIONS[1]])
            for ordinal,plan in plans(traces[VERSIONS[0]],versions[VERSIONS[0]],live):
                inputs.append((f"{family}-{suite}-p{ordinal}",suite,plan,versions[VERSIONS[0]]))
    kind="incompressible-half";source=control_source(kind,target)
    for suite in SUITES:
        trace,_=run_trace(kind+"-"+suite,suite,source,evidence,private,False)
        require(len(trace["packs"])==1,"one control pack")
        live={f["Key"] for f in trace["packs"][0]["Frames"][::2]}
        for ordinal,plan in plans(trace,source,live):
            inputs.append((f"{kind}-{suite}-p{ordinal}",suite,plan,source))
    require(len(inputs)==14 and {t for t,_,_,_ in inputs}==set(lock["packs"]),"pack matrix")
    samples=[];prepared=[]
    for tag,suite,plan,source in inputs:
        root=private/tag
        report=prepare_pack(tag,suite,plan,source,root,evidence,lock["packs"][tag])
        prepared.append(report)
        for block,mode,position,lane in launch_order():
            image=report["images"][lane];stem=f"{tag}-b{block}-{mode}-{lane}"
            args=["--compression-a2-real-read",suite,lane,mode,image["representation"],
                  str(evidence/(tag+".plan.json")),str(root/image["file"]),image["sha256"]]
            stdout=run_child(args,evidence/(stem+".stdout"),evidence/(stem+".stderr"),300)
            require(len(stdout.splitlines())==1,"one sample")
            row=strict_json(stdout)
            latency=check_sample(row,suite,lane,mode,image,report["random_order"],report["expected"][lane])
            samples.append(dict(tag=tag,suite=suite,block=block,mode=mode,position=position,lane=lane,
                                result=row,latency=latency))
        require(digest(root/"source.raw")==report["raw_sha256"] and
                digest(root/"C1-source.cslab2")==report["candidate_sha256"],"prepared image changed")
        if not not_control(tag):
            for name in ("source.raw","C1-source.cslab2"):
                shutil.copyfile(root/name,retained/(tag+"-"+name))
        shutil.rmtree(root)
    require(len(samples)==224 and len(prepared)==14 and len(list(retained.iterdir()))==4,"complete matrix")
    require(sum(len(s["result"]["random"]["LatencyTicks"]) for s in samples)==57344,"random measurement coverage")
    (evidence/"prepared.json").write_text(json.dumps(prepared,indent=2),encoding="utf-8")
    (evidence/"samples.jsonl").write_text("".join(json.dumps(s,separators=(",",":"))+"\n" for s in samples),encoding="utf-8")
    (evidence/"summary.json").write_text(json.dumps(dict(phase=PHASE,decision="DEFER",conditions=summarize(samples)),indent=2),encoding="utf-8")
    files=sorted(p for p in evidence.rglob("*") if p.is_file())
    (evidence/"complete.json").write_text(json.dumps(dict(phase=PHASE,run_id=run_id,packs=14,samples=224,
        random_requests=57344,retained_images=4,files={p.relative_to(evidence).as_posix():digest(p) for p in files}),indent=2),encoding="utf-8")
    print("224 read-only children; 57344 timed random reads; 14 locked source packs; pilot only")


if __name__=="__main__":main()
