"""Finite adversarial observation corpus, not a reachable-state or recovery model.

The independent symbolic oracle never calls the classifier, framing parser,
replay, recovery, or trusted-anchor functions. Synthetic bytes are independently
encoded; VERIFIED is an explicitly modeled full-reader receipt, not real Pack
validation. All cases lack mutation/publication authority.
"""
from collections import Counter
from dataclasses import asdict, dataclass
import argparse
import hashlib
import itertools
import json
from pathlib import Path
import re
import struct
import subprocess
from functools import lru_cache

from anchor_framing import Identity
from anchor_storage_model import Read, ReadKind
from intent_model import Binding
from integrated_pack_observation import Descriptor, PackRead, Verification, observe

VERSION = "observation-space-v1"
SUITES = ("sha256", "blake3")
HISTORIES = {
    "empty": (),
    "intent": ("I",),
    "prepared": ("I", "P"),
    "tx-conflict": ("T",),
    "pack-conflict": ("C",),
    "unrelated": ("U",),
}
ANCHORS = ("missing", "unavailable", "corrupt", "foreign", *HISTORIES)
LEDGERS = ("missing", "unavailable", "corrupt", "invalid-history", "incomplete", "oversized", *HISTORIES)
TEMPS = ("missing", "unavailable", "residual")
STABILITY = ("stable", "unstable")
PACKS = (
    "absent", "unavailable", "oversized", "empty-rejected", "prefix-rejected",
    "rejected", "unverified", "unowned", "exact", "foreign-id",
    "foreign-content", "foreign-suite", "foreign-length", "stale-receipt",
    "wrong-receipt-suite",
)
CASE_COUNT = 21600
PAIR_NAMES = frozenset((
    "UNSTABLE", "UNAVAILABLE", "MISSING_ANCHOR", "MISSING_LEDGER",
    "RESIDUAL_TEMP", "INVALID_ANCHOR", "INVALID_LEDGER", "INCOMPLETE_LEDGER",
    "LIMIT_EXCEEDED", "LEDGER_BEHIND", "TIP_CONFLICT", "UNANCHORED_EXTENSION",
    "EXACT_OBSERVED_ONLY",
))
VERDICT_NAMES = frozenset((
    "PAIR_NOT_EXACT", "BINDING_CONFLICT", "PACK_UNAVAILABLE", "PACK_LIMIT_EXCEEDED",
    "PACK_INVALID", "PACK_UNVERIFIED", "PACK_UNOWNED", "PACK_MISMATCH",
    "UNREGISTERED_PACK", "NO_INTENT_OBSERVED", "INTENT_PACK_ABSENT",
    "INTENT_PACK_EXACT", "PREPARED_PACK_MISSING", "PREPARED_PACK_EXACT_REVIEW",
))
# Explicitly pinned lab-v1 sizes, not production Pack limits.
LEDGER_LIMIT = 4096 * 192
PACK_LIMIT = 4 * 1024 * 1024
REPO_ID = bytes.fromhex("cd" * 32)
LEDGER_ID = bytes.fromhex("ab" * 32)
TX = "01" * 32
PACK_ID = "02" * 32


def sha(data):
    return hashlib.sha256(data).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


@dataclass(frozen=True)
class Case:
    suite: str
    anchor: str
    ledger: str
    temporary: str
    stability: str
    pack: str

    def __post_init__(self):
        require(all(type(v) is str and v in allowed for v, allowed in zip(
            (self.suite,self.anchor,self.ledger,self.temporary,self.stability,self.pack),
            (SUITES,ANCHORS,LEDGERS,TEMPS,STABILITY,PACKS))), "invalid case axis")

    @property
    def key(self):
        return "|".join((VERSION,self.suite,self.anchor,self.ledger,
                         self.temporary,self.stability,self.pack))

    @classmethod
    def parse(cls,key):
        require(type(key) is str,"invalid replay id")
        fields=key.split("|")
        require(len(fields)==7 and fields[0]==VERSION,"invalid replay version or extent")
        return cls(*fields[1:])


def cases():
    for args in itertools.product(SUITES,ANCHORS,LEDGERS,TEMPS,STABILITY,PACKS):
        yield Case(*args)


def expected_pair(c):
    # Ordered conditions are the observation contract, independent of byte
    # decoding. The history symbols stand for independently encoded records.
    table = (
        (c.stability == "unstable", "UNSTABLE"),
        ("unavailable" in (c.anchor,c.ledger,c.temporary), "UNAVAILABLE"),
        (c.anchor == "missing", "MISSING_ANCHOR"),
        (c.ledger == "missing", "MISSING_LEDGER"),
        (c.temporary == "residual", "RESIDUAL_TEMP"),
        (c.anchor in ("corrupt","foreign"), "INVALID_ANCHOR"),
        (c.ledger == "oversized", "LIMIT_EXCEEDED"),
        (c.ledger == "incomplete", "INCOMPLETE_LEDGER"),
        (c.ledger in ("corrupt","invalid-history"), "INVALID_LEDGER"),
    )
    for condition,result in table:
        if condition:
            return result
    a,l=HISTORIES[c.anchor],HISTORIES[c.ledger]
    if len(l)<len(a):
        return "LEDGER_BEHIND"
    if a!=l[:len(a)]:
        return "TIP_CONFLICT"
    return "EXACT_OBSERVED_ONLY" if len(a)==len(l) else "UNANCHORED_EXTENSION"


def expected(c):
    pair=expected_pair(c)
    if pair!="EXACT_OBSERVED_ONLY":
        verdict="PAIR_NOT_EXACT"
    elif c.ledger in ("tx-conflict","pack-conflict"):
        verdict="BINDING_CONFLICT"
    else:
        candidate={
            "empty":("NO_INTENT_OBSERVED","UNREGISTERED_PACK"),
            "unrelated":("NO_INTENT_OBSERVED","UNREGISTERED_PACK"),
            "intent":("INTENT_PACK_ABSENT","INTENT_PACK_EXACT"),
            "prepared":("PREPARED_PACK_MISSING","PREPARED_PACK_EXACT_REVIEW"),
        }[c.ledger]
        table={
            "absent":candidate[0],"exact":candidate[1],
            "unavailable":"PACK_UNAVAILABLE","oversized":"PACK_LIMIT_EXCEEDED",
            "empty-rejected":"PACK_INVALID","prefix-rejected":"PACK_INVALID",
            "rejected":"PACK_INVALID","unverified":"PACK_UNVERIFIED",
            "unowned":"PACK_UNOWNED",
            "foreign-id":"PACK_MISMATCH","foreign-content":"PACK_MISMATCH",
            "foreign-suite":"PACK_MISMATCH","foreign-length":"PACK_MISMATCH",
            "stale-receipt":"PACK_MISMATCH","wrong-receipt-suite":"PACK_MISMATCH",
        }
        verdict=table[c.pack]
    return (pair,verdict,"NONE")


def synthetic_pack(suite,*,pack_id=PACK_ID,payload=b"\0"*172):
    # This is deliberately not a physical RawPackReader fixture.
    return b"CSRAWPK0"+struct.pack("<HHHH",1,64,suite,0)+bytes.fromhex(pack_id)+bytes(16)+payload


def ledger_image(records):
    tip=hashlib.sha256(b"ChunkShift.IntentLab.Genesis.v1\0"+LEDGER_ID).digest()
    frames=[]
    for i,(kind,tx,pack,digest,size) in enumerate(records,1):
        body=struct.pack(">8sB7sQ32s32s32s32sQ",b"CSILAB01",kind,bytes(7),i,tip,
                         bytes.fromhex(tx),bytes.fromhex(pack),bytes.fromhex(digest),size)
        tip=hashlib.sha256(b"ChunkShift.IntentLab.Frame.v1\0"+LEDGER_ID+body).digest()
        frames.append(body+tip)
    return b"".join(frames),tip


def anchor_image(count,tip,repo=REPO_ID):
    body=struct.pack(">8sHH4s32s32sQ32s8s",b"CSALAB01",1,0,bytes(4),
                     repo,LEDGER_ID,count,tip,bytes(8))
    return body+hashlib.sha256(b"ChunkShift.AnchorLab.Record.v1\0"+body).digest()


def flip(data,offset):
    return data[:offset]+bytes([data[offset]^1])+data[offset+1:]


def receipt(raw,suite):
    return Descriptor(raw[16:48].hex(),sha(raw),len(raw),suite,1)


@lru_cache(maxsize=2)
def fixtures(suite):
    require(suite in SUITES,"unknown suite")
    suite_code=2 if suite=="sha256" else 1
    other_suite=3-suite_code
    raw=synthetic_pack(suite_code)
    binding=Binding(TX,PACK_ID,sha(raw),len(raw))
    record=(TX,PACK_ID,sha(raw),len(raw))
    symbols={
        "I":(1,*record),"P":(2,*record),
        "T":(1,TX,PACK_ID,"33"*32,len(raw)),
        "C":(1,"11"*32,PACK_ID,sha(raw),len(raw)),
        "U":(1,"11"*32,"22"*32,"33"*32,len(raw)),
    }
    hist={key:ledger_image(tuple(symbols[s] for s in symbols_in_history))
          for key,symbols_in_history in HISTORIES.items()}
    encoded={key:anchor_image(len(HISTORIES[key]),tip) for key,(_,tip) in hist.items()}
    missing=Read(ReadKind.MISSING);unavailable=Read(ReadKind.UNAVAILABLE)
    def read(data):
        return Read(ReadKind.BYTES,data)
    a={key:read(data) for key,data in encoded.items()}
    a.update(missing=missing,unavailable=unavailable,corrupt=read(flip(encoded["prepared"],159)),
             foreign=read(anchor_image(2,hist["prepared"][1],bytes.fromhex("ef"*32))))
    l={key:read(data) for key,(data,_) in hist.items()}
    l.update(missing=missing,unavailable=unavailable,corrupt=read(flip(hist["prepared"][0],191)),
             invalid_history=read(ledger_image((symbols["P"],))[0]),
             incomplete=read(hist["prepared"][0][:-1]),oversized=read(bytes(LEDGER_LIMIT+1)))
    l["invalid-history"]=l.pop("invalid_history")
    t=dict(missing=missing,unavailable=unavailable,residual=read(encoded["prepared"]))
    def verified(data,code,owned=True):
        return PackRead(read(data),Verification.VERIFIED,receipt(data,code),owned)
    def rejected(data):
        return PackRead(read(data),Verification.REJECTED,None,True)
    p={
        "absent":PackRead(missing,Verification.NOT_ATTEMPTED,None,False),
        "unavailable":PackRead(unavailable,Verification.NOT_ATTEMPTED,None,False),
        "oversized":PackRead(read(bytes(PACK_LIMIT+1)),Verification.NOT_ATTEMPTED,None,True),
        "empty-rejected":rejected(b""),"prefix-rejected":rejected(raw[:64]),
        "rejected":rejected(raw),
        "unverified":PackRead(read(raw),Verification.NOT_ATTEMPTED,None,True),
        "unowned":verified(raw,suite_code,False),"exact":verified(raw,suite_code),
        "foreign-id":verified(synthetic_pack(suite_code,pack_id="22"*32),suite_code),
        "foreign-content":verified(synthetic_pack(suite_code,payload=b"\1"*172),suite_code),
        "foreign-suite":verified(synthetic_pack(other_suite),other_suite),
        "foreign-length":verified(synthetic_pack(suite_code,payload=bytes(173)),suite_code),
        "stale-receipt":PackRead(read(flip(raw,80)),Verification.VERIFIED,receipt(raw,suite_code),True),
        "wrong-receipt-suite":PackRead(read(raw),Verification.VERIFIED,receipt(raw,other_suite),True),
    }
    require(set(a)==set(ANCHORS) and set(l)==set(LEDGERS) and
            set(t)==set(TEMPS) and set(p)==set(PACKS),"fixture axis drift")
    return Identity(REPO_ID,LEDGER_ID),binding,a,l,t,p


def evaluate(c,*,classifier=observe):
    identity,binding,a,l,t,p=fixtures(c.suite)
    out=classifier(identity,a[c.anchor],l[c.ledger],t[c.temporary],binding,p[c.pack],
                   stable_exclusive=c.stability=="stable")
    actual=(out.pair.name,out.verdict.name,out.authority)
    want=expected(c)
    return dict(case=c.key,expected=list(want),actual=list(actual),passed=actual==want)


def witnesses():
    # Physical acceptance references establish boundary correspondence only.
    # This symbolic projection is not a replay of archived Pack bytes.
    rows=[]
    for suite in SUITES:
        for origin,a,l,ack in (
            ("before-append","intent","intent",False),
            ("ledger-ahead","intent","prepared",False),
            ("before-ack","prepared","prepared",False),
            ("after-ack","prepared","prepared",True),
        ):
            c=Case(suite,a,l,"missing","stable","exact")
            row=evaluate(c)
            require(row["passed"],"ACK projection differs")
            rows.append(dict(suite=suite,origin=origin,ack_returned=ack,
                             case=c.key,result=row["actual"],evidence="PR571_LOGICAL_PROJECTION"))
        # Hypothetical joint rollback is expressly not physically qualified.
        c=Case(suite,"intent","intent","missing","stable","exact")
        rows.append(dict(suite=suite,origin="hypothetical-joint-rollback",
                         ack_returned=True,case=c.key,result=evaluate(c)["actual"],
                         evidence="HYPOTHETICAL_ONLY"))
    for suite in SUITES:
        w={r["origin"]:r for r in rows if r["suite"]==suite}
        for left,right in (("before-ack","after-ack"),("before-append","hypothetical-joint-rollback")):
            require(w[left]["case"]==w[right]["case"] and w[left]["result"]==w[right]["result"] and
                    w[left]["ack_returned"]!=w[right]["ack_returned"],"provenance equivalence lost")
    return rows


def corpus_manifest():
    def read_info(r):
        return dict(kind=r.kind.name,length=None if r.data is None else len(r.data),
                    sha256=None if r.data is None else sha(r.data))
    suites={}
    for suite in SUITES:
        ident,b,a,l,t,p=fixtures(suite)
        suites[suite]=dict(repository=ident.repository.hex(),ledger_id=ident.ledger.hex(),
            binding=asdict(b),anchors={k:read_info(v) for k,v in a.items()},
            ledgers={k:read_info(v) for k,v in l.items()},
            temporary={k:read_info(v) for k,v in t.items()},
            packs={k:dict(read=read_info(v.read),verification=v.verification.name,
                          owned=v.owned,descriptor=None if v.descriptor is None else asdict(v.descriptor))
                   for k,v in p.items()})
    return dict(version=VERSION,suites=suites,synthetic_only=True)


def canonical(obj):
    return (json.dumps(obj,sort_keys=True,separators=(",",":"),ensure_ascii=True)+"\n").encode("ascii")


def validate_rows(rows):
    # A missing/extra/reordered case cannot pass, even with full enum coverage.
    pairs=Counter();verdicts=Counter();suites=Counter()
    for c,row in itertools.zip_longest(cases(),rows):
        require(c is not None and row is not None,"case inventory extent differs")
        want=list(expected(c))
        require(row==dict(case=c.key,expected=want,actual=want,passed=True),
                "case mismatch: "+c.key)
        pairs[want[0]]+=1;verdicts[want[1]]+=1;suites[c.suite]+=1
    require(sum(suites.values())==CASE_COUNT and
            suites==Counter({s:CASE_COUNT//2 for s in SUITES}) and
            set(pairs)==PAIR_NAMES and set(verdicts)==VERDICT_NAMES,"coverage differs")
    return dict(cases=CASE_COUNT,pairs=dict(pairs),verdicts=dict(verdicts),suites=dict(suites),
                authority="NONE")


def write_evidence(output,commit):
    require(re.fullmatch(r"[0-9a-f]{40}",commit) is not None,"invalid commit")
    output.mkdir()
    with (output/"cases.jsonl").open("xb") as stream:
        for c in cases():
            row=evaluate(c);stream.write(canonical(row))
            # The first failing row is retained as a deterministic replay ID.
            require(row["passed"],"counterexample: "+c.key)
    data=(output/"cases.jsonl").read_bytes()
    coverage=validate_rows(json.loads(l) for l in data.splitlines())
    provenance=witnesses()
    manifest=canonical(corpus_manifest());wit=canonical(provenance)
    for name,value in (("corpus.json",manifest),("witnesses.json",wit)):
        with (output/name).open("xb") as stream:stream.write(value)
    summary=dict(version=VERSION,commit=commit,qualification="GENERATIVE_OBSERVATION_MODEL_ONLY",
                 **coverage,case_sha256=sha(data),corpus_sha256=sha(manifest),witness_sha256=sha(wit),
                 provenance_witnesses=len(provenance),physical_seed="PR571:7404232638",
                 physical_replay=False)
    with (output/"summary.json").open("xb") as stream:stream.write(canonical(summary))
    print(json.dumps(summary,sort_keys=True))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--output",type=Path)
    group.add_argument("--replay")
    args=parser.parse_args()
    if args.replay is not None:
        row=evaluate(Case.parse(args.replay))
        print(json.dumps(row,sort_keys=True))
        require(row["passed"],"replay mismatch")
    else:
        commit=subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip()
        write_evidence(args.output,commit)


if __name__=="__main__":
    main()
