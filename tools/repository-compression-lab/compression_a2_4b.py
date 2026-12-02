"""A2.4b operation attribution; paired uninstrumented B1 and profiled P1."""
import datetime as dt
import json
import os
from pathlib import Path
import platform
import shutil
import statistics
import subprocess
import sys
from compression_a2_1a import (FAMILIES,VERSIONS,SUITES,split_versions,run_trace,reachability,plans,control_source,
    LAB,ROOT,INGEST,PROJECT,DLL,prepare,digest,require,strict_json,canonical,prepare_pack,run_child,
    not_control,metrics,MODES)
from compression_a2_4a import identity,workspace,checked_sample
from audit_a2_1a_evidence import verify_pack

PHASE="A2_4B_OPERATION_ATTRIBUTION_ONLY"
VARIANTS=("B1","P1")
BLOCKS=4

def launch_order():
    for block in range(BLOCKS):
        for mode in (MODES if block%2==0 else MODES[::-1]):
            for position,variant in enumerate(VARIANTS if block%2==0 else VARIANTS[::-1]):
                yield block,mode,position,variant

def physical_lane(variant):
    require(variant in VARIANTS,"variant")
    return "C1"

def expected_stages(report,phase):
    image=report["images"]["C1"]
    raw=image["representation"]=="raw"
    frames=report["stored_frames"]
    n=len(frames)
    if phase=="qualify_open":
        result={"ImageSha":(1,image["physical_bytes"]),"Inventory":(1,0),
                "RawVerify" if raw else "CompressedOpen":(1,0)}
        order=list(range(n))
    elif phase in ("warm_random","random_cache_disabled"):
        result={}
        order=report["random_order"]
    elif phase in ("warm_sequential","sequential_one_group_cache"):
        result={}
        order=list(range(n))
    else:
        raise ValueError("unexpected phase "+phase)
    if raw:return result
    groups=[frames[i] for i in order]
    compressed=[f for f in groups if f["encoding"]==1]
    logical=sum(f["raw_bytes"] for f in groups)
    stored=sum(f["stored_bytes"] for f in groups)
    result.update(PayloadRead=(len(groups),stored),StoredCrc=(len(groups),stored),
                  LogicalHash=(len(groups),logical))
    if compressed:
        result.update(ZstdEnvelope=(len(compressed),sum(f["stored_bytes"] for f in compressed)),
                      ZstdDecode=(len(compressed),sum(f["raw_bytes"] for f in compressed)))
    if phase!="qualify_open":
        result["Lookup"]=(len(groups),0)
        result["OutputAlloc" if phase in ("warm_random","random_cache_disabled") else "OutputCopy"]=(len(groups),logical)
    return result

def validate_profile(row,report):
    phases={p["Name"]:p for p in row["phases"]}
    profile=row["profile_phases"]
    require(set(profile)==set(phases),"profile phase inventory")
    pairs=row["timer_pair_ticks"]
    require(len(pairs)==64 and all(type(t) is int and t>=0 for t in pairs),"timer calibration")
    attribution={}
    for name,p in phases.items():
        wanted=expected_stages(report,name)
        entries=profile[name]
        require(type(entries) is list and len(entries)==len(wanted),"stage coverage "+name)
        actual={}
        total=0
        for counter in entries:
            require(set(counter)=={"Name","Calls","Bytes","Ticks"} and
                    counter["Name"] in wanted and counter["Name"] not in actual and
                    type(counter["Calls"]) is int and type(counter["Bytes"]) is int and
                    type(counter["Ticks"]) is int and counter["Ticks"]>=0,"stage counter")
            stage=counter["Name"]
            require((counter["Calls"],counter["Bytes"])==wanted[stage],"stage call/byte ledger "+stage)
            actual[stage]=counter["Ticks"]
            total+=counter["Ticks"]
        require(set(actual)==set(wanted),"stage set")
        # Timed random lookup has a tighter reader-only denominator. Other
        # phases include the external per-read oracle and snapshots.
        denominator=sum(row["random"]["LatencyTicks"]) if name=="random_cache_disabled" else p["WallTicks"]
        require(0<denominator<=p["WallTicks"] and total<=denominator,"disjoint interval bound "+name)
        attribution[name]=dict(denominator_ticks=denominator,unattributed_ticks=denominator-total,
            stages={stage:dict(ticks=ticks,fraction=ticks/denominator) for stage,ticks in actual.items()})
    return attribution

def validate_sample(row,tag,suite,mode,block,position,variant,report):
    sample=checked_sample(row,tag,suite,mode,block,position,"B1",report)
    sample["variant"]=variant
    if variant=="P1":
        sample["attribution"]=validate_profile(row,report)
    else:
        require("profile_phases" not in row and "timer_pair_ticks" not in row,"uninstrumented schema")
    return sample

def stats(values):
    return dict(median=statistics.median(values),minimum=min(values),maximum=max(values)) if values else None

def summarize(samples):
    result=[]
    for tag in sorted({s["tag"] for s in samples}):
        for mode in MODES:
            pairs=[]
            for block in range(BLOCKS):
                pair=[s for s in samples if (s["tag"],s["mode"],s["block"])==(tag,mode,block)]
                require(len(pair)==2 and {s["variant"] for s in pair}==set(VARIANTS),"profile pair")
                a,b=(metrics(next(s for s in pair if s["variant"]==v)) for v in VARIANTS)
                pairs.append(dict(block=block,B1=a,P1=b,ratios={k:(b[k]/v if v>0 else None) for k,v in a.items()}))
            profiles=[s for s in samples if (s["tag"],s["mode"],s["variant"])==(tag,mode,"P1")]
            require(len(profiles)==BLOCKS,"profile samples")
            stages={}
            for name in profiles[0]["attribution"]:
                a=[s["attribution"][name] for s in profiles]
                stages[name]=dict(
                    denominator_us=stats([v["denominator_ticks"]*1e6/s["result"]["stopwatch_frequency"] for s,v in zip(profiles,a)]),
                    unattributed_fraction=stats([v["unattributed_ticks"]/v["denominator_ticks"] for v in a]),
                    fractions={k:stats([v["stages"][k]["fraction"] for v in a]) for k in a[0]["stages"]})
            result.append(dict(tag=tag,mode=mode,n=BLOCKS,pairs=pairs,
                overhead_ratios={k:stats([p["ratios"][k] for p in pairs if p["ratios"][k] is not None]) for k in pairs[0]["ratios"]},
                attribution=stages,timer_pair_ticks=[stats(s["result"]["timer_pair_ticks"]) for s in profiles]))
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
    pilot_lock=strict_json((LAB/"a2-4a-pilot-lock.json").read_text(encoding="utf-8"))
    require(pilot_lock["phase"]=="A2_4A_PILOT_IDENTITY_LOCK_V1" and
            canonical(pilot_lock["packs"])==pilot_lock["canonical_sha256"] and
            set(pilot_lock["packs"])==set(lock["packs"]),"pilot identity lock")
    require(lock["phase"]=="A2_1A_PREBUILT_SOURCE_LOCK_V1" and len(lock["packs"])==14,"source lock")
    source_lock=INGEST/"holdout-lock.json"
    files=[p for p in LAB.iterdir() if p.is_file()]+[source_lock,INGEST/"prepare_holdout.py",ROOT/"global.json",
        ROOT/"Directory.Packages.props",ROOT/"docs/benchmarks/REPO-COMP-001-A2-4B-PROTOCOL.md",
        ROOT/".github/workflows/repository-compression-a2-4b.yml"]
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
        verify_pack(plan,report,lock["packs"][tag],tag)
        require(identity(report)==pilot_lock["packs"][tag],"accepted pilot identity drift")
        prepared.append(report)
        for block,mode,position,variant in launch_order():
            lane=physical_lane(variant)
            image=report["images"][lane];stem=f"{tag}-b{block}-{mode}-{variant}"
            args=["--compression-a2-profile-read" if variant=="P1" else "--compression-a2-reuse-read",suite,lane,mode,image["representation"],
                  str(evidence/(tag+".plan.json")),str(root/image["file"]),image["sha256"]]
            stdout=run_child(args,evidence/(stem+".stdout"),evidence/(stem+".stderr"),300)
            require(len(stdout.splitlines())==1,"one sample")
            row=strict_json(stdout)
            samples.append(validate_sample(row,tag,suite,mode,block,position,variant,report))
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
    print("224 paired B1/P1 children; 57344 timed random reads; 14 locked pack identities; attribution only")


if __name__=="__main__":main()
