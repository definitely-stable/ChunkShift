"""A2.4c symmetric CRC32C reader pilot and independent polynomial oracle."""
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
from compression_a2_1a import (FAMILIES,VERSIONS,SUITES,split_versions,run_trace,reachability,plans,control_source,
    LAB,ROOT,INGEST,PROJECT,DLL,prepare,digest,require,strict_json,canonical,prepare_pack,run_child,
    not_control,metrics,MODES,check_sample)
from compression_a2_4a import identity,workspace
from audit_a2_1a_evidence import verify_pack,verify_sample
from audit_a1e1b import raw_image
from audit_a1d import inspect

PHASE="A2_4C_SYMMETRIC_CRC_PILOT_ONLY"
VARIANTS=("C0","C0H","B1","B2")
ORDERS=((0,1,3,2),(1,2,0,3),(2,3,1,0),(3,0,2,1))
BLOCKS=4

def launch_order():
    for block,order in enumerate(ORDERS):
        for mode in (MODES if block%2==0 else MODES[::-1]):
            for position,i in enumerate(order):
                yield block,mode,position,VARIANTS[i]

def physical_lane(variant):
    require(variant in VARIANTS,"variant")
    return "C0" if variant.startswith("C0") else "C1"

def accelerated(variant):
    return variant in ("C0H","B2")

def reference_table():
    table=[]
    for i in range(256):
        c=i
        for _ in range(8):
            c=(c>>1)^(0x82f63b78 if c&1 else 0)
        table.append(c)
    return table

def fixture(n):
    return b"".join(hashlib.sha256(struct.pack("<i",i)).digest() for i in range((n+31)//32))[:n]

def vector_oracle():
    # Compute once per extent with zero state; CRC linearity gives arbitrary
    # seeds using the same zero-byte transition, independent of hardware.
    table=reference_table()
    source=fixture(262144+16)
    lengths=list(range(258))+[511,512,513,4095,4096,4097,65535,65536,65537,262143,262144]
    seeds=(0,0xffffffff,0x12345678,0x80000001)
    shifts={}
    for seed in seeds:
        c=seed; values={0:c}
        wanted=set(lengths)
        for n in range(1,max(lengths)+1):
            c=table[c&255]^(c>>8)
            if n in wanted:values[n]=c
        shifts[seed]=values
    h=hashlib.sha256();cases=splits=0
    wanted=set(lengths)
    for offset in range(16):
        c=0;values={0:0}
        for n,b in enumerate(source[offset:offset+max(lengths)],1):
            c=table[(c^b)&255]^(c>>8)
            if n in wanted:values[n]=c
        for length in lengths:
            for seed in seeds:
                h.update(struct.pack("<iiII",offset,length,seed,values[length]^shifts[seed][length]))
                cases+=1;splits+=len({0,length//2,length})
    return dict(cases=cases,split_cases=splits,vectors_sha256=h.hexdigest())

def selftest(output,evidence,host):
    reference=vector_oracle()
    results={}
    for kind in ("native","disabled"):
        path=evidence/("selftest-"+kind)
        env=os.environ.copy()
        if kind=="disabled":
            env["DOTNET_EnableHWIntrinsic"]="0"
            env["COMPlus_EnableHWIntrinsic"]="0"
        child=subprocess.run(["dotnet",str(DLL),"--compression-a2-crc-selftest",str(path)],
                             cwd=ROOT,env=env,capture_output=True,text=True,timeout=600)
        (evidence/(kind+".selftest.stdout")).write_text(child.stdout,encoding="utf-8")
        (evidence/(kind+".selftest.stderr")).write_text(child.stderr,encoding="utf-8")
        require(child.returncode==0 and not child.stdout.strip() and not child.stderr.strip(),"CRC selftest "+kind)
        row=strict_json((path/"result.json").read_text(encoding="utf-8"))
        expected_backend="portable" if kind=="disabled" else ("arm64-crc" if host=="ubuntu-24.04-arm" else "sse42-x64")
        require(row["phase"]=="A2_4C_CRC_EQUIVALENCE" and row["backend"]==expected_backend and
                all(row[k]==v for k,v in reference.items()),"CRC vector/backend identity "+kind)
        labels={s+":"+t for s in SUITES for t in ("raw-read","raw-verify","raw-trailer","compressed-read","compressed-verify")}
        require(type(row["cancellation_cases"]) is int and row["cancellation_cases"]==4 and
                len(row["labels"])==10 and set(row["labels"])==labels and len(row["images"])==2 and
                {v["suite"] for v in row["images"]}==set(SUITES),"selftest coverage")
        expected_data=[bytes(262144),fixture(65537),bytes([17])*16385]
        for im in row["images"]:
            suite=im["suite"]
            raw,keys,data,rh=raw_image(path/(suite+".raw"),suite)
            comp,groups,ck,cd=inspect(path/(suite+".cslab2"),suite,"C1")
            require(keys==ck and list(data.values())==expected_data and data==cd and
                    (raw,rh,comp["Physical"],comp["Sha256"])==
                    (im["raw_bytes"],im["raw_sha256"],im["compressed_bytes"],im["compressed_sha256"]),
                    "actual selftest images")
            require(len(groups)==3 and {g["encoding"] for g in groups}=={0,1},"mixed encoding witness")
        results[kind]=row
    require([i["compressed_sha256"] for i in results["native"]["images"]]==
            [i["compressed_sha256"] for i in results["disabled"]["images"]],"encoded selftest drift")
    (evidence/"crc-vector-oracle.json").write_text(json.dumps(reference,indent=2),encoding="utf-8")
    return results["native"]["backend"]

def validate_sample(row,tag,suite,mode,block,position,variant,report,backend):
    lane=physical_lane(variant)
    im=report["images"][lane]
    require(row["reuse_requested"] is True and type(row["payload_scratch_bytes"]) is int and
            row["payload_scratch_bytes"]==(workspace(report) if lane=="C1" else 0),"workspace identity")
    if accelerated(variant):
        require(row["crc_backend"]==backend,"hardware backend witness")
    else:
        require("crc_backend" not in row,"portable baseline schema")
    require("profile_phases" not in row and "timer_pair_ticks" not in row,"unprofiled samples")
    latency=check_sample(row,suite,lane,mode,im,report["random_order"],report["expected"][lane])
    sample=dict(tag=tag,suite=suite,block=block,mode=mode,position=position,lane=lane,
                variant=variant,result=row,latency=latency)
    require(verify_sample(sample,tag,suite,block,mode,position,lane,report["images"],
        report["random_order"],report["expected"])==metrics(sample),"independent metrics")
    return sample

def stats(values):
    return dict(median=statistics.median(values),minimum=min(values),maximum=max(values)) if values else None

def summarize(samples):
    result=[]
    comparisons=(("C0H","C0"),("B2","B1"),("B1","C0"),("B2","C0H"))
    for tag in sorted({s["tag"] for s in samples}):
        for mode in MODES:
            pairs=[]
            for block in range(BLOCKS):
                rows=[s for s in samples if (s["tag"],s["mode"],s["block"])==(tag,mode,block)]
                require(len(rows)==4 and {s["variant"] for s in rows}==set(VARIANTS),"quartet")
                values={s["variant"]:metrics(s) for s in rows}
                ratios={a+"/"+b:{k:(values[a][k]/v if v>0 else None) for k,v in values[b].items()}
                        for a,b in comparisons}
                pairs.append(dict(block=block,metrics=values,ratios=ratios))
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
        ROOT/"Directory.Packages.props",ROOT/"docs/benchmarks/REPO-COMP-001-A2-4C-PROTOCOL.md",
        ROOT/".github/workflows/repository-compression-a2-4c.yml"]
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
    backend=selftest(output,evidence,host)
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
            args=["--compression-a2-crc-read" if accelerated(variant) else "--compression-a2-reuse-read",suite,lane,mode,image["representation"],
                  str(evidence/(tag+".plan.json")),str(root/image["file"]),image["sha256"]]
            stdout=run_child(args,evidence/(stem+".stdout"),evidence/(stem+".stderr"),300)
            require(len(stdout.splitlines())==1,"one sample")
            row=strict_json(stdout)
            samples.append(validate_sample(row,tag,suite,mode,block,position,variant,report,backend))
        require(digest(root/"source.raw")==report["raw_sha256"] and
                digest(root/"C1-source.cslab2")==report["candidate_sha256"],"prepared image changed")
        if not not_control(tag):
            for name in ("source.raw","C1-source.cslab2"):
                shutil.copyfile(root/name,retained/(tag+"-"+name))
        shutil.rmtree(root)
    require(len(samples)==448 and len(prepared)==14 and len(list(retained.iterdir()))==4,"complete matrix")
    require(sum(len(s["result"]["random"]["LatencyTicks"]) for s in samples)==114688,"random measurement coverage")
    (evidence/"prepared.json").write_text(json.dumps(prepared,indent=2),encoding="utf-8")
    (evidence/"samples.jsonl").write_text("".join(json.dumps(s,separators=(",",":"))+"\n" for s in samples),encoding="utf-8")
    (evidence/"summary.json").write_text(json.dumps(dict(phase=PHASE,decision="DEFER",conditions=summarize(samples)),indent=2),encoding="utf-8")
    files=sorted(p for p in evidence.rglob("*") if p.is_file())
    (evidence/"complete.json").write_text(json.dumps(dict(phase=PHASE,run_id=run_id,packs=14,samples=448,
        random_requests=114688,retained_images=12,crc_backend=backend,files={p.relative_to(evidence).as_posix():digest(p) for p in files}),indent=2),encoding="utf-8")
    print("448 matched CRC children; 114688 timed random reads; 14 locked pack identities; pilot only")


if __name__=="__main__":main()
