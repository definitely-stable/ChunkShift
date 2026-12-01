"""Hosted actual R/H/K replay; bind input to independently audited A1e.0 traces."""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import struct
import subprocess
import sys

from compression_a1e0 import FAMILIES, VERSIONS, SUITES, split_versions, verify_trace, reachability
from compression_a0 import LAB, ROOT, INGEST, PROJECT, DLL, prepare, digest, require
from compression_a1b import strict_json
from audit_a1e1b import audit
from physical_replay_lock import check_replay

PHASE="A1E1B_PHYSICAL_LIFECYCLE_ONLY"
LOCK={
 "linux-versioned-8.0.0-blake3":"3b526400bd214c056ba5a07f0bbe518bf143e949c3850202b6d52a65ea895be9",
 "linux-versioned-8.0.0-sha256":"decda85637613c40e23560b5657d1048390df03e53d73152a9d2be8e15318999",
 "linux-versioned-8.0.1-blake3":"465cd487e3e62c951b96a5ebc63a9f874383ee3d49d7af631033d875db97821e",
 "linux-versioned-8.0.1-sha256":"8f1ccf5e3c2542d25a8bc35c1f15b401b68a9e7e2d25758d4c5d0016d6c96d95",
 "win-versioned-8.0.0-blake3":"857a1a1cb1a1ea373b543965176927cb538bb4dc2ef4668727aed256d8d287d8",
 "win-versioned-8.0.0-sha256":"066e2676a31393df3b0471a5bfaf420a24e530b276eca03d50e736b548d7acb0",
 "win-versioned-8.0.1-blake3":"e1ebb1c9d32e6c14431a07770cfa17925c488a10b3d4ad1406ad55dbc9a45693",
 "win-versioned-8.0.1-sha256":"331c4ea6cf106e63dd740c1f690d5b3dd0564eda9cbaa469848e886fd8ddadc0"}
CONTROL={
 "incompressible-half":"135c4b5f51d8c6f37bacfa1a6586f58046915a9b6ebac5e9f2b1ee9c7fc7e76e",
 "compressible-empty":"358af9a849b47a9b3e802f4659fb48ce15fa948cc7ac023303dfc4e150fd9138"}
MIB=1048576


def canonical(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,separators=(",",":")).encode()).hexdigest()


def run_trace(tag,suite,source,evidence,private,locked):
    child=subprocess.run(["dotnet",str(DLL),"--compression-a1e-trace",suite,str(source["path"]),
        source["sha256"],str(private)],cwd=ROOT,capture_output=True,text=True,timeout=300)
    (evidence/(tag+".stdout")).write_text(child.stdout,encoding="utf-8")
    (evidence/(tag+".stderr")).write_text(child.stderr,encoding="utf-8")
    require(child.returncode==0 and not child.stderr.strip() and len(child.stdout.splitlines())==1,"trace "+tag)
    row=strict_json(child.stdout)
    if locked:require(canonical(row)==LOCK[tag],"audited A1e.0 trace drift")
    return row,verify_trace(row,source,suite)


def plans(row,source,live):
    first={}
    offset=0
    for o in row["occurrences"]:
        first.setdefault(o["Key"],(offset,o["Sha256"]))
        offset+=o["Length"]
    require(offset==source["bytes"],"source coverage")
    for p in row["packs"]:
        frames=[dict(Key=f["Key"],Length=f["Length"],Offset=first[f["Key"]][0],
            Sha256=first[f["Key"]][1],Live=f["Key"] in live) for f in p["Frames"]]
        yield p["Ordinal"],dict(SourceSha256=source["sha256"],RawPhysicalBytes=p["PhysicalBytes"],Frames=frames)


def run_pack(tag,suite,plan,source,evidence,private):
    path=evidence/(tag+".plan.json")
    path.write_text(json.dumps(plan,indent=2),encoding="utf-8")
    images=private/tag
    child=subprocess.run(["dotnet",str(DLL),"--compression-a1e1b",suite,str(path),str(source["path"]),str(images)],
        cwd=ROOT,capture_output=True,text=True,timeout=900)
    (evidence/(tag+".physical.stdout")).write_text(child.stdout,encoding="utf-8")
    (evidence/(tag+".physical.stderr")).write_text(child.stderr,encoding="utf-8")
    require(child.returncode==0 and not child.stderr.strip() and len(child.stdout.splitlines())==1,"physical "+tag)
    result=audit(plan,source["path"],images,strict_json(child.stdout),suite)
    (evidence/(tag+".audit.json")).write_text(json.dumps(result,indent=2),encoding="utf-8")
    shutil.rmtree(images)
    return result


def control_source(kind,target):
    p=target/(kind+".bin")
    with p.open("xb") as out:
        if kind=="incompressible-half":
            for i in range(4*MIB//32):out.write(hashlib.sha256(struct.pack("<Q",i)).digest())
        else:
            for i in range(32):out.write(bytes([i+1])*131072)
    require(p.stat().st_size==4*MIB and digest(p)==CONTROL[kind],"control lock")
    return dict(path=p,bytes=4*MIB,sha256=CONTROL[kind])


def main():
    require(os.getenv("GITHUB_ACTIONS")=="true","hosted only")
    output=Path(sys.argv[1]).resolve()
    require(output!=ROOT and ROOT not in output.parents,"external output")
    output.mkdir(parents=True,exist_ok=False)
    evidence=output/"evidence";evidence.mkdir()
    private=output/"private";private.mkdir()
    target=output/"versions";target.mkdir()
    def git(*args):return subprocess.check_output(["git",*args],cwd=ROOT,text=True).strip()
    require(not git("status","--porcelain"),"dirty checkout")
    head=git("rev-parse","HEAD");lane=sys.argv[2];machine=platform.machine().lower()
    require((lane=="windows-2025" and platform.system()=="Windows" and machine in ("amd64","x86_64"))
        or (lane=="ubuntu-24.04" and platform.system()=="Linux" and machine=="x86_64")
        or (lane=="ubuntu-24.04-arm" and platform.system()=="Linux" and machine in ("aarch64","arm64")),"host identity")
    now=dt.datetime.now(dt.timezone.utc)
    run_id=f"REPO-COMP-001/RUN-{now:%Y%m%d}-{os.environ['GITHUB_RUN_ID']}{os.environ['GITHUB_RUN_ATTEMPT']}-{head[:12]}-{lane}"
    lock_path=INGEST/"holdout-lock.json"
    files=[p for p in LAB.iterdir() if p.is_file()]+[lock_path,INGEST/"prepare_holdout.py",
        ROOT/"Directory.Packages.props",ROOT/"docs/benchmarks/REPO-COMP-001-A1E1B-PROTOCOL.md",
        ROOT/".github/workflows/repository-compression-a1e1b.yml"]
    manifest=dict(phase=PHASE,head=head,run_id=run_id,lane=lane,host=platform.platform(),arch=machine,
        trace_origin=dict(head="666eab202ba29a7814a85673fc30e08d8cc516b2",run=46727762191,artifact=15532828437,
            zip_sha256="7430d5e281836127f144e617d4a8d34a3a6a1f78d150f042081ebe30334c9dfb",canonical_sha256=LOCK),
        fingerprints={p.relative_to(ROOT).as_posix():digest(p) for p in files})
    (evidence/"manifest.json").write_text(json.dumps(manifest,indent=2),encoding="utf-8")
    subprocess.run(["dotnet","build",str(PROJECT),"-c","Release"],cwd=ROOT,check=True)
    sources=output/"sources";prepare(sources,strict_json(lock_path.read_text(encoding="utf-8")))
    replay=strict_json((sources/"holdout-preflight.json").read_text(encoding="utf-8"))
    shutil.copyfile(sources/"holdout-preflight.json",evidence/"replay.json")
    reports=[]
    for family,rid in FAMILIES.items():
        versions=split_versions(sources,replay,family,rid,target)
        for suite in SUITES:
            traces={};seen={}
            for v in VERSIONS:
                traces[v],seen[v]=run_trace(f"{family}-{v}-{suite}",suite,versions[v],evidence,private,True)
            summary,live=reachability(seen[VERSIONS[0]],seen[VERSIONS[1]])
            require(len(traces[VERSIONS[0]]["packs"])==3,"locked old pack count")
            for ordinal,plan in plans(traces[VERSIONS[0]],versions[VERSIONS[0]],live):
                tag=f"{family}-{suite}-p{ordinal}"
                result=run_pack(tag,suite,plan,versions[VERSIONS[0]],evidence,private)
                reports.append(dict(family=family,suite=suite,pack=ordinal,reachability=summary,**result))
    for kind in CONTROL:
        source=control_source(kind,target)
        for suite in SUITES:
            trace,seen=run_trace(kind+"-"+suite,suite,source,evidence,private,False)
            require(len(trace["packs"])==1,"one control pack")
            ordered=[f["Key"] for f in trace["packs"][0]["Frames"]]
            live=set(ordered[::2]) if kind=="incompressible-half" else set()
            for ordinal,plan in plans(trace,source,live):
                result=run_pack(f"{kind}-{suite}-p{ordinal}",suite,plan,source,evidence,private)
                for row in result["rows"]:
                    if kind=="incompressible-half":
                        require(row["source_kind"]=="raw" and row["chosen"]=="raw" and row["dead_bytes"]==0,"raw path witness")
                        if row["lane"]!="C0":
                            require(row["source_candidate_bytes"]>row["source_raw_bytes"],"old raw fallback")
                            if row["policy"]=="R":
                                require(row["candidate_bytes"]>row["raw_bytes"],"destination raw fallback")
                    else:
                        require(row["chosen"]=="none" and row["chosen_bytes"]==0 and row["retained_chunks"]==0,"all-dead witness")
                        if row["lane"]!="C0":require(row["source_kind"]=="compressed","compressed all-dead")
                reports.append(dict(family=kind,suite=suite,pack=ordinal,**result))
    require(len(reports)==16 and sum(len(r["rows"]) for r in reports)==192,"complete replay")
    replay_lock=strict_json((LAB/"a1e1b-physical-lock.json").read_text(encoding="utf-8"))
    locked_plans={f'{r["family"]}-{r["suite"]}-p{r["pack"]}':
        strict_json((evidence/f'{r["family"]}-{r["suite"]}-p{r["pack"]}.plan.json').read_text(encoding="utf-8"))
        for r in reports}
    checked=check_replay(reports,locked_plans,replay_lock)
    (evidence/"physical-replay-check.json").write_text(json.dumps(checked,indent=2),encoding="utf-8")
    (evidence/"physical.json").write_text(json.dumps(dict(phase=PHASE,reports=reports),indent=2),encoding="utf-8")
    files=sorted(p for p in evidence.iterdir() if p.is_file())
    (evidence/"complete.json").write_text(json.dumps(dict(phase=PHASE,run_id=run_id,pack_reports=16,rows=192,
        files={p.name:digest(p) for p in files}),indent=2),encoding="utf-8")
    print("192 physical policy rows: 144 real + 48 controls; every actual image independently audited")


if __name__=="__main__":main()
