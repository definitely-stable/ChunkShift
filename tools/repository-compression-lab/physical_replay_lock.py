"""Deterministic physical replay lock. Raw PackIds are deliberately not stable."""
import hashlib
import json

def canonical(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,separators=(",",":")).encode()).hexdigest()

def require(ok,message):
    if not ok:
        raise ValueError(message)

def normalize(report,plan):
    images=report["image_sha256"]
    require(type(images) is dict and report["images"]==len(images),"image inventory")
    for name,digest in images.items():
        require(name.endswith((".raw",".cslab2")) and isinstance(digest,str) and
                len(digest)==64 and bytes.fromhex(digest).hex()==digest,"image identity")
    normalized=dict(report)
    # Raw writer uses random opaque PackId. Only its image digest is excluded;
    # every raw file name, raw extent, inventory, decision and counter remains.
    normalized["image_sha256"]={n:h for n,h in images.items() if n.endswith(".cslab2")}
    normalized["raw_image_names"]=sorted(n for n in images if n.endswith(".raw"))
    normalized["plan"]=plan
    return normalized

def check_replay(reports,plans,lock):
    require(lock["phase"]=="A1E1B_PHYSICAL_REPLAY_LOCK_V1","lock phase")
    expected=lock["reports"]
    require(len(expected)==16 and canonical(expected)==lock["canonical_sha256"],"lock digest")
    actual={}
    for report in reports:
        tag=f'{report["family"]}-{report["suite"]}-p{report["pack"]}'
        require(tag in expected and tag in plans and tag not in actual,"unexpected/duplicate report "+tag)
        digest=canonical(normalize(report,plans[tag]))
        require(digest==expected[tag],"physical replay drift "+tag)
        actual[tag]=digest
    require(set(actual)==set(expected)==set(plans),"incomplete replay lock")
    require(canonical(actual)==lock["canonical_sha256"],"physical replay digest")
    return dict(phase=lock["phase"],origin_head=lock["head"],origin_run=lock["run"],
                reports=actual,canonical_sha256=canonical(actual))
