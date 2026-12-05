"""Frozen bounded restart corpus and independent axis/commitment reference."""
import argparse
from dataclasses import asdict,replace
import hashlib
import itertools
import json
from pathlib import Path
import re
import struct
import subprocess

from anchor_framing import Record as AnchorRecord,encode
from anchor_storage_model import Read,ReadKind
from intent_framing import encode_history
from intent_model import Binding,InvalidIntent,Kind,Record
from observation_state_space import canonical,require,sha
from recovery_proposal_corpus import seeds,setup,requested,fresh,exercise
from durable_trust import Provision,Stored,Witness,Cut,admit,advance

VERSION="durable-trust-v1"
QUALIFICATION="DURABLE_TRUST_CONTRACT_ONLY"
TOPOLOGIES=("independent","witness-shares-repo","witness-shares-source",
            "unqualified","unauthenticated")
SOURCES=("old","new","fork","old-renumbered","new-old-generation","missing","corrupt")
WITNESSES=("old","new","missing","foreign-domain","wrong-commitment")
REPOS=("old","new","fork","corrupt")
CUTS=("BEFORE_LOCAL","AFTER_LOCAL","AFTER_WITNESS","AFTER_ACK")


def reference_seal(p,generation,history):
    # Independent reference, no calls to derive/admit, framing scan or
    # checkpoint wire encoder. Reconstruct known framed prefix and digest.
    tip=hashlib.sha256(b"ChunkShift.IntentLab.Genesis.v1\0"+p.identity.ledger).digest()
    count=len(history)//192
    require(len(history)==192*count,"invalid fixture extent")
    for n in range(count):
        raw=history[n*192:(n+1)*192]
        body=raw[:160]
        require(body[:8]==b"CSILAB01" and body[8] in (1,2) and body[9:16]==bytes(7) and
                struct.unpack_from(">Q",body,16)[0]==n+1 and body[24:56]==tip,
                "fixture chain differs")
        tip=hashlib.sha256(b"ChunkShift.IntentLab.Frame.v1\0"+p.identity.ledger+body).digest()
        require(raw[160:]==tip,"fixture frame digest differs")
    fields={"repository":p.identity.repository.hex(),"ledger":p.identity.ledger.hex(),
            "transaction":p.binding.transaction,"pack":p.binding.pack,"digest":p.binding.digest,
            "length":p.binding.length,"suite":p.suite,"repository_domain":p.repository_domain,
            "source_domain":p.source_domain,"witness_domain":p.witness_domain,
            "generation":generation,"count":count,"tip":tip.hex(),
            "history_sha256":hashlib.sha256(history).hexdigest()}
    raw=json.dumps(fields,ensure_ascii=True,sort_keys=True,separators=(",",":")).encode("ascii")
    return Witness(p.witness_domain,generation,
                   hashlib.sha256(b"ChunkShift.DurableTrustLab.v1\0"+raw).hexdigest())


def provision(cp,topology):
    return Provision(cp.identity,cp.binding,cp.suite,"a1"*32,"a2"*32,
                     "a1"*32 if topology=="witness-shares-repo" else
                     "a2"*32 if topology=="witness-shares-source" else "a3"*32,
                     topology!="unqualified",topology!="unauthenticated")


def histories(c,cp):
    records=(Record(Kind.INTENT,cp.binding),)
    if c.ledger=="prepared":
        records+=(Record(Kind.PREPARED,cp.binding),)
    extra=Record(Kind.INTENT,Binding("e1"*32,"e2"*32,"e3"*32,236))
    other=Record(Kind.INTENT,Binding("f1"*32,"f2"*32,"f3"*32,236))
    return {name:encode_history(cp.identity.ledger,r) for name,r in
            (("old",records),("new",records+(extra,)),("fork",records+(other,)))}


def fixture(c):
    cp,sample=setup(c)
    h=histories(c,cp)
    require(h["old"][1]==cp.anchor,"seed anchor differs")
    images={}
    for name,(raw,anchor) in h.items():
        images[name]=replace(sample,current=Read(ReadKind.BYTES,encode(AnchorRecord(cp.identity,anchor))),
                             ledger=Read(ReadKind.BYTES,raw))
    images["corrupt"]=replace(images["old"],ledger=Read(ReadKind.BYTES,b"corrupt"))
    old,new,fork=(h[n][0] for n in ("old","new","fork"))
    sources=dict(old=Stored(1,old),new=Stored(2,new),fork=Stored(2,fork),
                 missing=None,corrupt=Stored(2,b"corrupt"))
    sources["old-renumbered"]=Stored(2,old)
    sources["new-old-generation"]=Stored(1,new)
    return cp,h,images,sources


def witnesses(p,h):
    old=reference_seal(p,1,h["old"][0])
    new=reference_seal(p,2,h["new"][0])
    return {"old":old,"new":new,"missing":None,
            "foreign-domain":replace(new,domain="a4"*32),
            "wrong-commitment":replace(new,commitment="00"*32)}


def outcome(p,source,witness,sample,scope):
    try:
        cp=admit(p,source,witness)
    except InvalidIntent:
        cp=None
    review=exercise(cp,sample,scope,fresh(sample))
    return dict(admitted=cp is not None,**review)


def expected(admitted,validated):
    return dict(admitted=admitted,issued=validated,validated=validated,replay_denied=True,
                authority="NONE",ack_status="UNKNOWN")


def build():
    rows,cuts,limits,inputs=[],[],[],[]
    for c in seeds():
        cp,h,images,sources=fixture(c)
        scope=requested(c)
        topology_inputs={}
        for t in TOPOLOGIES:
            p=provision(cp,t)
            w=witnesses(p,h)
            topology_inputs[t]=dict(repository_domain=p.repository_domain,source_domain=p.source_domain,
                witness_domain=p.witness_domain,independent=p.independent,
                authenticated_current=p.authenticated_current,
                witnesses={k:None if v is None else asdict(v) for k,v in w.items()})
            for s,k,r in itertools.product(SOURCES,WITNESSES,REPOS):
                actual=outcome(p,sources[s],w[k],images[r],scope)
                admitted=t=="independent" and s==k and k in ("old","new")
                valid=admitted and r==s
                require(actual==expected(admitted,valid),"restart matrix differs")
                rows.append(dict(case=c.key,topology=t,source=s,witness=k,repository=r,**actual))
        p=provision(cp,"independent")
        w=witnesses(p,h)
        for cut,r in itertools.product(CUTS,REPOS[:3]):
            result=advance(p,sources["old"],w["old"],w["old"],h["new"][0],Cut[cut])
            source_name="old" if cut=="BEFORE_LOCAL" else "new"
            witness_name="old" if cut in ("BEFORE_LOCAL","AFTER_LOCAL") else "new"
            ack=cut=="AFTER_ACK"
            require(result.source==sources[source_name] and result.witness==w[witness_name]
                    and result.ack_returned is ack,"cut state differs")
            actual=outcome(p,result.source,result.witness,images[r],scope)
            admitted=cut!="AFTER_LOCAL"
            valid=admitted and r==source_name
            require(actual==expected(admitted,valid),"cut outcome differs")
            cuts.append(dict(case=c.key,cut=cut,repository=r,source=source_name,
                             witness=witness_name,modeled_ack_returned=ack,**actual))
        # Two worlds expose precisely the same inputs; one is legitimate old
        # truth and the other violates the independent-current assumption.
        # The latter MUST NOT be counted as an in-model rollback rejection.
        actual=outcome(p,sources["old"],w["old"],images["old"],scope)
        require(actual==expected(True,True),"old-world control differs")
        limits.append(dict(case=c.key,visible_source="old",visible_witness="old",
            visible_repository="old",legitimate_prior=actual,
            hypothetical_joint_rollback=actual,distinguishable=False,
            joint_rollback_outside_assumption=True))
        inputs.append(dict(case=c.key,scope=scope.name,repository=cp.identity.repository.hex(),
                           ledger=cp.identity.ledger.hex(),binding=asdict(cp.binding),suite=cp.suite,
                           histories={k:dict(bytes=v[0].hex(),count=v[1].count,tip=v[1].tip.hex())
                                      for k,v in h.items()},topologies=topology_inputs))
    require(len(rows)==4200 and len(cuts)==72 and len(limits)==len(inputs)==6,
            "inventory differs")
    require(len({(r["case"],r["topology"],r["source"],r["witness"],r["repository"]) for r in rows})==4200,
            "duplicate restart row")
    summary=dict(matrix=len(rows),cuts=len(cuts),limits=len(limits),
                 matrix_admitted=sum(r["admitted"] for r in rows),
                 matrix_validated=sum(r["validated"] for r in rows),
                 cut_admitted=sum(r["admitted"] for r in cuts),
                 cut_validated=sum(r["validated"] for r in cuts),
                 cut_modeled_ack_returned=sum(r["modeled_ack_returned"] for r in cuts),
                 replay_denied=sum(r["replay_denied"] for r in rows+cuts),
                 authority="NONE",ack_status="UNKNOWN",physical_durability=False,
                 qualified_backend=False,joint_rollback_protected=False)
    require(tuple(summary[k] for k in ("matrix_admitted","matrix_validated","cut_admitted",
            "cut_validated","cut_modeled_ack_returned","replay_denied"))==(48,12,54,18,18,4272),
            "summary differs")
    return rows,cuts,limits,inputs,summary


def write_evidence(output,commit):
    require(re.fullmatch(r"[0-9a-f]{40}",commit) is not None,"invalid commit")
    rows,cuts,limits,inputs,summary=build()
    output.mkdir()
    data={"matrix.jsonl":b"".join(canonical(r) for r in rows),
          "cuts.jsonl":b"".join(canonical(r) for r in cuts),
          "limits.json":canonical(limits),"fixtures.json":canonical(inputs)}
    for name,raw in data.items():
        with (output/name).open("xb") as stream:
            stream.write(raw)
    summary.update(version=VERSION,qualification=QUALIFICATION,commit=commit,
                   hashes={n:sha(b) for n,b in data.items()})
    with (output/"summary.json").open("xb") as stream:
        stream.write(canonical(summary))
    print(json.dumps(summary,sort_keys=True))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    write_evidence(args.output,subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip())
