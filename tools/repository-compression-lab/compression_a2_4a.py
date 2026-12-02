"""A2.4a matched C0/C1/B1 reader experiment; preserve accepted A2.1a preparation."""
import datetime as dt
import itertools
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
    not_control,check_sample,metrics,MODES)
from audit_a2_1a_evidence import verify_pack, verify_sample

PHASE="A2_4A_BOUNDED_READER_PILOT_ONLY"
VARIANTS=("C0","C1","B1")
ORDERS=tuple(itertools.permutations(VARIANTS))
BLOCKS=len(ORDERS)

def launch_order():
    for block,variants in enumerate(ORDERS):
        for mode in (MODES if block%2==0 else MODES[::-1]):
            for position,variant in enumerate(variants):
                yield block,mode,position,variant

def physical_lane(variant):
    return "C0" if variant=="C0" else "C1"

def identity(report):
    return canonical(dict(plan_sha256=report["plan_sha256"],stored_frames=report["stored_frames"],
        raw_bytes=report["raw_bytes"],candidate_bytes=report["candidate_bytes"],
        candidate_sha256=report["candidate_sha256"],random_order=report["random_order"],
        expected=report["expected"],chosen=report["images"]["C1"]["representation"]))

def workspace(report):
    if report["images"]["C1"]["representation"]=="raw":return 0
    return max(f["raw_bytes"] for f in report["stored_frames"])+max(
        (f["stored_bytes"] for f in report["stored_frames"] if f["encoding"]==1),default=0)

def checked_sample(row,tag,suite,mode,block,position,variant,report):
    lane=physical_lane(variant)
    image=report["images"][lane]
    if variant=="B1":
        require(row["reuse_requested"] is True and type(row["payload_scratch_bytes"]) is int and
                row["payload_scratch_bytes"]==workspace(report)<=524288,"workspace witness")
    else:
        require("reuse_requested" not in row and "payload_scratch_bytes" not in row,"baseline schema")
    latency=check_sample(row,suite,lane,mode,image,report["random_order"],report["expected"][lane])
    sample=dict(tag=tag,suite=suite,block=block,mode=mode,position=position,lane=lane,
                variant=variant,result=row,latency=latency)
    independent=verify_sample(sample,tag,suite,block,mode,position,lane,report["images"],
        report["random_order"],report["expected"])
    require(independent==metrics(sample),"independent metrics")
    return sample

def summarize(samples):
    result=[]
    for tag in sorted({s["tag"] for s in samples}):
        for mode in MODES:
            pairs=[]
            for block in range(BLOCKS):
                rows=[s for s in samples if (s["tag"],s["mode"],s["block"])==(tag,mode,block)]
                require(len(rows)==3 and {s["variant"] for s in rows}==set(VARIANTS),"triplet")
                values={s["variant"]:metrics(s) for s in rows}
                ratios={}
                for a,b in (("C1","C0"),("B1","C1"),("B1","C0")):
                    ratios[a+"/"+b]={k:(values[a][k]/v if v>0 else None) for k,v in values[b].items()}
                pairs.append(dict(block=block,metrics=values,ratios=ratios))
            def stats(v):
                return dict(median=statistics.median(v),minimum=min(v),maximum=max(v)) if v else None
            result.append(dict(tag=tag,mode=mode,n=BLOCKS,pairs=pairs,ratios={
                comp:{k:stats([p["ratios"][comp][k] for p in pairs if p["ratios"][comp][k] is not None])
                    for k in pairs[0]["ratios"][comp]} for comp in pairs[0]["ratios"]}))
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
        ROOT/"Directory.Packages.props",ROOT/"docs/benchmarks/REPO-COMP-001-A2-4A-PROTOCOL.md",
        ROOT/".github/workflows/repository-compression-a2-4a.yml"]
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
    selftest=evidence/"selftest"
    run_child(["--compression-a2-reuse-selftest",str(selftest)],
              evidence/"selftest.stdout",evidence/"selftest.stderr",300)
    selfdoc=strict_json((selftest/"result.json").read_text(encoding="utf-8"))
    require(selfdoc["phase"]=="A2_4A_REUSE_CORRECTNESS" and len(selfdoc["rows"])==2 and
            len(selfdoc["labels"])==16 and len(set(selfdoc["labels"]))==16 and
            all(r["checked_reads"]==17 and 0<r["workspace_bytes"]<=524288 for r in selfdoc["rows"]),
            "selftest coverage")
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
            args=["--compression-a2-reuse-read" if variant=="B1" else "--compression-a2-real-read",suite,lane,mode,image["representation"],
                  str(evidence/(tag+".plan.json")),str(root/image["file"]),image["sha256"]]
            stdout=run_child(args,evidence/(stem+".stdout"),evidence/(stem+".stderr"),300)
            require(len(stdout.splitlines())==1,"one sample")
            row=strict_json(stdout)
            samples.append(checked_sample(row,tag,suite,mode,block,position,variant,report))
        require(digest(root/"source.raw")==report["raw_sha256"] and
                digest(root/"C1-source.cslab2")==report["candidate_sha256"],"prepared image changed")
        if not not_control(tag):
            for name in ("source.raw","C1-source.cslab2"):
                shutil.copyfile(root/name,retained/(tag+"-"+name))
        shutil.rmtree(root)
    require(len(samples)==504 and len(prepared)==14 and len(list(retained.iterdir()))==4,"complete matrix")
    require(sum(len(s["result"]["random"]["LatencyTicks"]) for s in samples)==129024,"random measurement coverage")
    (evidence/"prepared.json").write_text(json.dumps(prepared,indent=2),encoding="utf-8")
    (evidence/"samples.jsonl").write_text("".join(json.dumps(s,separators=(",",":"))+"\n" for s in samples),encoding="utf-8")
    (evidence/"summary.json").write_text(json.dumps(dict(phase=PHASE,decision="DEFER",conditions=summarize(samples)),indent=2),encoding="utf-8")
    files=sorted(p for p in evidence.rglob("*") if p.is_file())
    (evidence/"complete.json").write_text(json.dumps(dict(phase=PHASE,run_id=run_id,packs=14,samples=504,
        random_requests=129024,retained_images=4,files={p.relative_to(evidence).as_posix():digest(p) for p in files}),indent=2),encoding="utf-8")
    print("504 read-only children; 129024 timed random reads; 14 accepted pack identities; bounded-reader pilot only")


if __name__=="__main__":main()
