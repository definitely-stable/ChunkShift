"""Calibration identity lock; deliberately not a timing lock."""
import hashlib
import json

KINDS=("mixed","incompressible")
SUITES=("sha256","blake3")
LANES=("C0","C1","C2","C3")
ORDERS=((0,1,3,2),(1,2,0,3),(2,3,1,0),(3,0,2,1))
PHASE="A2_0_DETERMINISTIC_METROLOGY_LOCK_V1"
FIELDS=("phase","kind","suite","lane","fixture_sha256","keys","random_order",
        "raw_bytes","candidate_bytes","candidate_sha256","chosen","chosen_bytes")

def canonical(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,separators=(",",":")).encode()).hexdigest()

def require(ok,message):
    if not ok:
        raise ValueError(message)

def identity(row):
    result={k:row[k] for k in FIELDS}
    for name in ("random","sequential"):
        result[name]={k:v for k,v in row[name].items() if k!="LatencyTicks"}
    result["phase_names"]=[p["Name"] for p in row["phases"]]
    return result

def check_calibration(samples,lock):
    require(lock["phase"]==PHASE,"lock phase")
    expected=lock["conditions"]
    conditions={f"{k}-{s}-{l}" for k in KINDS for s in SUITES for l in LANES}
    require(set(expected)==conditions and canonical(expected)==lock["canonical_sha256"],"lock identity")
    launch=[]
    base=[(k,s) for k in KINDS for s in SUITES]
    for b,order in enumerate(ORDERS):
        for kind,suite in base[b:]+base[:b]:
            for pos,index in enumerate(order):
                launch.append((b,kind,suite,pos,LANES[index]))
    require(len(samples)==len(launch)==64,"sample matrix")
    actual={}
    for sample,wanted in zip(samples,launch):
        key=(sample["block"],sample["kind"],sample["suite"],sample["position"],sample["lane"])
        require(key==wanted,"launch order")
        row=sample["result"]
        require((row["kind"],row["suite"],row["lane"])==(key[1],key[2],key[4]),"sample identity")
        tag=f"{key[1]}-{key[2]}-{key[4]}"
        digest=canonical(identity(row))
        require(digest==expected[tag],"calibration drift "+tag)
        require(actual.setdefault(tag,digest)==digest,"block drift")
    require(actual==expected and canonical(actual)==lock["canonical_sha256"],"incomplete calibration lock")
    return dict(phase=PHASE,origin_head=lock["head"],origin_run=lock["run"],
                conditions=actual,canonical_sha256=canonical(actual),samples=len(samples))
