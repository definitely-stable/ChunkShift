"""Hosted A2.0 metrology calibration: no production adoption or performance gate."""
import datetime as dt
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import shutil
import statistics
import struct
import subprocess
import sys

from compression_a0 import LAB, ROOT, PROJECT, DLL, digest, require
from compression_a1b import strict_json
from audit_a1d import inspect
from audit_a1b import crc32c
from calibration_replay_lock import check_calibration

MIB = 1048576
CHUNK = 65536
COUNT = 64
PHASE = "A2_0_METROLOGY_ONLY"
KINDS = ("mixed", "incompressible")
SUITES = ("sha256", "blake3")
LANES = ("C0", "C1", "C2", "C3")
# Balanced Latin square: each lane occurs once at each position and each
# ordered pair of distinct adjacent lanes occurs once over four rounds.
ORDERS = ((0,1,3,2),(1,2,0,3),(2,3,1,0),(3,0,2,1))


def sha(b):
    return hashlib.sha256(b).hexdigest()


def raw_image(path,suite):
    require(236<=path.stat().st_size<=40*MIB,"raw physical cap")
    b=path.read_bytes()
    require(b[:8]==b"CSRAWPK0" and struct.unpack_from("<4H",b,8)==
            (1,64,2 if suite=="sha256" else 1,0) and not any(b[48:64]),"raw header")
    footer=len(b)-104
    trailer=len(b)-40
    magic,off,length,version,flags,physical,crc,reserved=struct.unpack_from("<8sQIHHQII",b,trailer)
    require((magic,off,length,version,flags,physical,reserved)==
            (b"CSRAWTR0",footer,64,1,0,len(b),0) and crc==crc32c(b[trailer:trailer+32]),"raw trailer")
    magic,count,flags,payload,ds,db,hs,hb,reserved=struct.unpack_from("<8sII6Q",b,footer)
    require(magic==b"CSRAWFT0" and flags==reserved==0 and 0<count<=8192 and
            ds==64+payload and db==32*count and hs==ds+db and hb==36*count and hs+hb==footer,
            "raw footer")
    keys=[None]*count
    prior=None
    for i in range(count):
        k,ordinal=struct.unpack_from("<32sI",b,hs+36*i)
        require(ordinal<count and keys[ordinal] is None and (prior is None or prior<k),"raw sorted index")
        keys[ordinal]=k.hex()
        prior=k
    data={}
    at=64
    for i,k in enumerate(keys):
        offset,stored,raw,crc,encoding,flags=struct.unpack_from("<QQQIHH",b,ds+32*i)
        require(offset==at and 0<stored==raw<=262144 and at+stored<=ds and encoding==flags==0,"raw frame")
        chunk=b[at:at+stored]
        require(crc32c(chunk)==crc and (suite!="sha256" or sha(chunk)==k),"raw frame digest")
        data[k]=chunk
        at+=stored
    require(at==ds and len(data)==count,"raw coverage")
    return len(b),keys,data,sha(b)



def fixture(kind):
    return [bytes([i+1])*CHUNK if kind=="mixed" and i<COUNT//2 else
            b"".join(hashlib.sha256(struct.pack("<ii",i,j)).digest() for j in range(CHUNK//32))
            for i in range(COUNT)]


def schedule():
    return [hashlib.sha256(struct.pack("<ii",20261202,i)).digest()[0]%COUNT for i in range(256)]


def nearest_rank(values,p):
    require(bool(values) and 0<p<=1,"quantile domain")
    return sorted(values)[math.ceil(len(values)*p)-1]


def plan_order():
    # Rotate family/suite order as well; sample process is always fresh.
    conditions=[(k,s) for k in KINDS for s in SUITES]
    for block,order in enumerate(ORDERS):
        for kind,suite in conditions[block:]+conditions[:block]:
            for position,index in enumerate(order):
                yield block,kind,suite,position,LANES[index]


def validate_phase(row,name):
    require(row["Name"]==name,"phase identity")
    for field in ("WallTicks","CpuTicks","AllocatedBytes","Gen0","Gen1","Gen2"):
        require(type(row[field]) is int and row[field]>=0,"counter "+field)
    for field in ("WorkingSetBefore","WorkingSetAfter","ProcessPeakAfter"):
        require(type(row[field]) is int and row[field]>0,"memory snapshot "+field)


def validate_measurement(row,lane):
    names=["raw_build","raw_verify"]+([] if lane=="C0" else ["candidate_build","candidate_verify"])+[
        "random_cache_disabled","sequential_one_group_cache"]
    require(type(row["stopwatch_frequency"]) is int and row["stopwatch_frequency"]>0
            and type(row["stopwatch_high_resolution"]) is bool and type(row["pid"]) is int and row["pid"]>0,
            "clock/process identity")
    require([p["Name"] for p in row["phases"]]==names,"ordered phases")
    for p,n in zip(row["phases"],names):
        validate_phase(p,n)
        require(p["WallTicks"]>0,"zero phase wall time")
    validate_phase(row["envelope"],"measured_envelope")
    require(len(row["overhead"])==16,"overhead sample count")
    for p in row["overhead"]:validate_phase(p,"empty")
    for f in ("WallTicks","CpuTicks","AllocatedBytes","Gen0","Gen1","Gen2"):
        require(row["envelope"][f]>=sum(p[f] for p in row["phases"]),"envelope below phase sum "+f)
    times=row["random"]["LatencyTicks"]
    require(len(times)==256 and all(type(t) is int and t>=0 for t in times),"latency sample vector")
    require(sum(times)<=row["phases"][-2]["WallTicks"],"latency interval sum")
    require(row["sequential"]["LatencyTicks"]==[],"sequential timing boundary")


def audit(row,kind,suite,lane,root,chunks):
    require((row["phase"],row["kind"],row["suite"],row["lane"])==(PHASE,kind,suite,lane),"sample identity")
    validate_measurement(row,lane)
    raw,keys,decoded,rh=raw_image(root/"raw.pack",suite)
    expected=dict(zip(keys,chunks))
    require(len(keys)==COUNT and keys==row["keys"] and decoded==expected and
            row["raw_bytes"]==raw==COUNT*CHUNK+168+68*COUNT and row["raw_sha256"]==rh,"raw actual image")
    require(row["fixture_sha256"]==sha(b"".join(chunks)),"fixture digest")
    names={"raw.pack"}
    groupmap={}
    candidate=0
    if lane!="C0":
        names.add("candidate.cslab2")
        metrics,groups,ck,cd=inspect(root/"candidate.cslab2",suite,lane)
        require(ck==keys and cd==expected and metrics["Sha256"]==row["candidate_sha256"],"candidate image")
        candidate=metrics["Physical"]
        per_group={"C1":1,"C2":4,"C3":16}[lane]
        require([[m[0] for m in g["members"]] for g in groups]==
                [keys[i:i+per_group] for i in range(0,COUNT,per_group)],"group geometry")
        groupmap={m[0]:(gidx,len(g["encoded"]),g["raw"])
                  for gidx,g in enumerate(groups) for m in g["members"]}
    else:require(row["candidate_sha256"] is None,"C0 candidate")
    require(candidate==row["candidate_bytes"] and {p.name for p in root.iterdir()}==names,"image set")
    compressed=0<candidate<raw
    require(row["chosen"]==("compressed" if compressed else "raw") and
            row["chosen_bytes"]==(candidate if compressed else raw),"strict physical selection")
    require((kind=="mixed" and lane!="C0" and compressed) or
            ((kind=="incompressible" or lane=="C0") and not compressed),"fixture selection witness")
    if kind=="incompressible" and lane!="C0":
        require(candidate-raw==32*len(groups)>0 and all(g["encoding"]==0 for g in groups),
                "metadata expansion witness")
    order=schedule()
    require(row["random_order"]==order,"frozen random schedule")
    for label,indices,cache in (("random",order,False),("sequential",list(range(COUNT)),True)):
        fetched=materialized=0
        prior=None
        h=hashlib.sha256()
        for i in indices:
            h.update(chunks[i])
            if compressed:
                g,stored,raw_group=groupmap[keys[i]]
                if not cache or prior!=g:
                    fetched+=stored;materialized+=raw_group
                prior=g
            else:
                fetched+=CHUNK;materialized+=CHUNK
        read=row[label]
        require((read["Count"],read["LogicalBytes"],read["FetchedBytes"],read["MaterializedRawBytes"],
                 read["OutputSha256"])==(len(indices),len(indices)*CHUNK,fetched,materialized,h.hexdigest()),
                "independent read ledger "+label)
    # Independent timings cannot be recreated from an artifact; validate raw
    # vector and phase arithmetic only, then derive quantiles independently.
    frequency=row["stopwatch_frequency"]
    quantiles={f"p{int(p*100)}_us":nearest_rank(row["random"]["LatencyTicks"],p)*1e6/frequency
               for p in (.5,.95,.99)}
    return dict(raw_sha256=rh,candidate_sha256=row["candidate_sha256"],fixture_sha256=row["fixture_sha256"],
                chosen=row["chosen"],chosen_bytes=row["chosen_bytes"],random_fetched=row["random"]["FetchedBytes"],
                random_materialized=row["random"]["MaterializedRawBytes"],sequential_fetched=row["sequential"]["FetchedBytes"],
                sequential_materialized=row["sequential"]["MaterializedRawBytes"],latency=quantiles)


def summaries(samples):
    result=[]
    for kind in KINDS:
        for suite in SUITES:
            for lane in LANES:
                group=[s for s in samples if (s["kind"],s["suite"],s["lane"])==(kind,suite,lane)]
                require(len(group)==4 and {s["block"] for s in group}==set(range(4)),"complete blocks")
                phases=[]
                for name in [p["Name"] for p in group[0]["result"]["phases"]]+["measured_envelope"]:
                    values=[]
                    for s in group:
                        row=s["result"]
                        p=row["envelope"] if name=="measured_envelope" else next(p for p in row["phases"] if p["Name"]==name)
                        values.append(dict(wall_ms=p["WallTicks"]*1000/row["stopwatch_frequency"],
                                           cpu_ms=p["CpuTicks"]/10000,allocated_bytes=p["AllocatedBytes"]))
                    phases.append(dict(name=name,metrics={f:dict(median=statistics.median(v[f] for v in values),
                        minimum=min(v[f] for v in values),maximum=max(v[f] for v in values)) for f in values[0]}))
                result.append(dict(kind=kind,suite=suite,lane=lane,n=4,phases=phases,
                    random_latency_us={k:dict(median=statistics.median(s["audit"]["latency"][k] for s in group),
                        minimum=min(s["audit"]["latency"][k] for s in group),maximum=max(s["audit"]["latency"][k] for s in group))
                        for k in ("p50_us","p95_us","p99_us")}))
    return result


def main():
    require(os.getenv("GITHUB_ACTIONS")=="true","hosted only")
    output=Path(sys.argv[1]).resolve()
    require(output!=ROOT and ROOT not in output.parents,"external output")
    output.mkdir(parents=True,exist_ok=False)
    evidence=output/"evidence";evidence.mkdir()
    private=output/"private";private.mkdir()
    def git(*args):return subprocess.check_output(["git",*args],cwd=ROOT,text=True).strip()
    require(not git("status","--porcelain"),"dirty checkout")
    head=git("rev-parse","HEAD");host=sys.argv[2];machine=platform.machine().lower()
    require((host=="windows-2025" and platform.system()=="Windows" and machine in ("amd64","x86_64")) or
            (host=="ubuntu-24.04" and platform.system()=="Linux" and machine=="x86_64") or
            (host=="ubuntu-24.04-arm" and platform.system()=="Linux" and machine in ("aarch64","arm64")),
            "host identity")
    now=dt.datetime.now(dt.timezone.utc)
    run_id=f"REPO-COMP-001/RUN-{now:%Y%m%d}-{os.environ['GITHUB_RUN_ID']}{os.environ['GITHUB_RUN_ATTEMPT']}-{head[:12]}-{host}"
    fingerprints=[p for p in LAB.iterdir() if p.is_file()]+[ROOT/"Directory.Packages.props",ROOT/"global.json",
        ROOT/"docs/benchmarks/REPO-COMP-001-A2-0-PROTOCOL.md",ROOT/".github/workflows/repository-compression-a2-calibration.yml"]
    cpuinfo=Path("/proc/cpuinfo")
    cpu=(next((l.split(":",1)[1].strip() for l in cpuinfo.read_text().splitlines() if l.startswith("model name")),
              platform.processor()) if cpuinfo.is_file() else os.getenv("PROCESSOR_IDENTIFIER",platform.processor()))
    manifest=dict(experiment="REPO-COMP-001",phase=PHASE,issue=138,head=head,run_id=run_id,dirty=False,host=host,
        os=platform.platform(),arch=machine,cpu=cpu,logical_cpus=os.cpu_count(),python=platform.python_version(),
        runtime=subprocess.check_output(["dotnet","--info"],text=True),
        started_utc=now.isoformat(),jit_environment={k:v for k,v in os.environ.items() if k.startswith(("DOTNET_","COMPlus_"))},
        isolation="one fresh child per sample; no OS cache flush; includes first-use JIT",
        fingerprints={p.relative_to(ROOT).as_posix():digest(p) for p in fingerprints})
    (evidence/"manifest.json").write_text(json.dumps(manifest,indent=2),encoding="utf-8")
    subprocess.run(["dotnet","build",str(PROJECT),"-c","Release"],cwd=ROOT,check=True)
    fixtures={k:fixture(k) for k in KINDS}
    samples=[]
    retained=evidence/"representative";retained.mkdir()
    for block,kind,suite,position,lane in plan_order():
        tag=f"b{block}-{kind}-{suite}-{lane}"
        root=private/tag
        command=["dotnet",str(DLL),"--compression-a2-calibration",kind,suite,lane,str(root)]
        child=subprocess.run(command,cwd=ROOT,capture_output=True,text=True,timeout=300)
        (evidence/(tag+".stdout")).write_text(child.stdout,encoding="utf-8")
        (evidence/(tag+".stderr")).write_text(child.stderr,encoding="utf-8")
        require(child.returncode==0 and not child.stderr.strip() and len(child.stdout.splitlines())==1,"child "+tag)
        row=strict_json(child.stdout)
        oracle=audit(row,kind,suite,lane,root,fixtures[kind])
        samples.append(dict(block=block,position=position,kind=kind,suite=suite,lane=lane,command=command,result=row,audit=oracle))
        if block==0:
            # One representative image per condition, not every timing sample.
            name="raw.pack" if lane=="C0" else "candidate.cslab2"
            shutil.copyfile(root/name,retained/(tag+"-"+name))
        shutil.rmtree(root)
    require(len(samples)==64 and len(list(retained.iterdir()))==16,"complete calibration matrix")
    # Cross-block physical and read determinism, raw PackId hashes intentionally excluded.
    for k in KINDS:
        for s in SUITES:
            for l in LANES:
                rows=[x["result"] for x in samples if (x["kind"],x["suite"],x["lane"])==(k,s,l)]
                def identity(row):
                    return (row["fixture_sha256"],row["keys"],row["raw_bytes"],row["candidate_bytes"],
                            row["candidate_sha256"],row["chosen"],row["chosen_bytes"],
                            {n:{f:v for f,v in row[n].items() if f!="LatencyTicks"} for n in ("random","sequential")})
                require(len(rows)==4 and all(identity(row)==identity(rows[0]) for row in rows),"physical repeat drift")
    replay_lock=strict_json((LAB/"a2-calibration-lock.json").read_text(encoding="utf-8"))
    checked=check_calibration(samples,replay_lock)
    (evidence/"calibration-replay-check.json").write_text(json.dumps(checked,indent=2),encoding="utf-8")
    (evidence/"samples.jsonl").write_text("".join(json.dumps(s,separators=(",",":"))+"\n" for s in samples),encoding="utf-8")
    (evidence/"summary.json").write_text(json.dumps(dict(phase=PHASE,decision="DEFER",conditions=summaries(samples)),indent=2),encoding="utf-8")
    files=sorted(p for p in evidence.rglob("*") if p.is_file())
    (evidence/"complete.json").write_text(json.dumps(dict(phase=PHASE,run_id=run_id,samples=64,representative_images=16,
        files={p.relative_to(evidence).as_posix():digest(p) for p in files}),indent=2),encoding="utf-8")
    print("64 isolated samples; 16384 timed random reads; 16 representative images; metrology only")


if __name__=="__main__":main()
