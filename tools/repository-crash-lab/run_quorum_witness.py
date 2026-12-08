"""Physical same-host quorum witness experiment; no independent domains or authority."""
import argparse
from dataclasses import asdict,replace
import hashlib
from itertools import product
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile

from run_etcd_witness import denied, write, command
from run_external_anchor import worker as anchor_worker, replace_file
from checkpoint_provider import wire, parse, shape
from durable_trust_corpus import fixture, provision as trust_provision, witnesses, reference_seal
from recovery_proposal_corpus import seeds
from external_anchor import Record, ZERO, record_digest, decode_record, parse_log
from quorum_witness import Policy, provision, fingerprint, sign_vote, verify_vote, certificate
from intent_model import InvalidIntent
from recovery_proposal import require

QUALIFICATION="QUORUM_WITNESS_NON_EQUIVOCATION_ONLY"


def worker(root, raw):
    request=parse(raw)
    require(type(request) is dict,"invalid witness request")
    cfg=parse((root/"policy.json").read_bytes())
    shape(cfg,("members","scope","member"))
    policy=Policy(tuple(cfg["members"]),cfg["scope"])
    member=cfg["member"]
    require(type(member) is int and 0<=member<4 and
            fingerprint(root/"public.pem")==policy.members[member],"witness identity differs")
    if request.get("op")!="vote":
        require(request.get("op") in ("genesis","advance"),"invalid witness operation")
        require(decode_record(request["record"]).cluster==policy.scope,"foreign scope")
        return anchor_worker(root,raw)
    shape(request,("op","record","challenge"))
    record=decode_record(request["record"])
    path=root/"anchor.log"
    require(path.is_file() and not path.is_symlink() and path.stat().st_size<=32768,
            "anchor unavailable")
    require(parse_log(path.read_bytes())[-1]==record,"witness head mismatch")
    return sign_vote(root/"private.pem",policy,member,record,request["challenge"])


def run(root,evidence):
    timeline,fixtures,rows,checks=[],[],[],[]
    all_keys,nonces=set(),set()
    def nonce():
        value=secrets.token_hex(32)
        require(value!=ZERO and value not in nonces,"nonce collision")
        nonces.add(value)
        return value
    def event(kind,**fields):
        timeline.append(dict(sequence=len(timeline),kind=kind,**fields))
    def digest(raw):
        return hashlib.sha256(raw).hexdigest()
    def read_head(path):
        return path.read_bytes() if path.exists() else b""

    write(evidence/"openssl-version.txt",command("openssl","version"))
    try:
        for i,c in enumerate(seeds()):
            cp,h,images,sources=fixture(c)
            p=trust_provision(cp,"independent")
            w=witnesses(p,h)
            w["fork"]=reference_seal(p,2,h["fork"][0])
            old=Record(cp.identity.repository.hex(),cp.identity.ledger.hex(),p.witness_domain,
                       nonce(),1,1,w["old"].commitment,ZERO)
            new=replace(old,generation=2,fence=2,commitment=w["new"].commitment,previous=record_digest(old))
            fork=replace(new,commitment=w["fork"].commitment)
            case_root=root/f"case-{i}"
            case_root.mkdir()
            dirs=tuple(case_root/f"witness-{j}" for j in range(4))
            publics=tuple(d/"public.pem" for d in dirs)
            for d,pub in zip(dirs,publics):
                d.mkdir(mode=0o700)
                command("openssl","genpkey","-algorithm","ED25519","-out",str(d/"private.pem"))
                (d/"private.pem").chmod(0o600)
                command("openssl","pkey","-in",str(d/"private.pem"),"-pubout","-out",str(pub))
            policy=provision(publics,old.cluster)
            require(not (set(policy.members)&all_keys),"duplicate cross-fixture key")
            all_keys.update(policy.members)
            for j,d in enumerate(dirs):
                write(d/"policy.json",wire(dict(members=policy.members,scope=policy.scope,member=j)))
                write(evidence/f"case-{i}-witness-{j}.pem",publics[j].read_bytes())
            old_log=wire(asdict(old))+b"\n"
            def invoke(j,request,expect=None):
                path=dirs[j]/"anchor.log"
                before=read_head(path)
                proc=subprocess.Popen([sys.executable,"-B",str(Path(__file__).resolve()),"--worker",str(dirs[j])],
                                      stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
                try:
                    out,err=proc.communicate(wire(request),timeout=20)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.communicate()
                    raise
                require(len(out)<=4096 and len(err)<=1024,"worker output extent")
                after=read_head(path)
                event("worker",case=c.key,member=j,pid=proc.pid,request=request,exitcode=proc.returncode,
                      stdout=out.decode("ascii"),stderr=err.decode("ascii"),
                      before_sha256=digest(before),after_sha256=digest(after))
                if expect is not None:
                    require(proc.returncode==2 and out==b"" and err==expect.encode()+b"\n" and
                            before==after,"wrong witness refusal")
                    return None
                require(proc.returncode==0 and err==b"","witness worker failed")
                result=parse(out)
                if request["op"]=="vote":
                    require(before==after,"vote changed state")
                else:
                    record=decode_record(request["record"])
                    require(result==dict(record=asdict(record)) and
                            after==before+wire(asdict(record))+b"\n","transition readback differs")
                return result
            def advance(j,record):
                invoke(j,dict(op="advance",expected=record_digest(old),record=asdict(record)))
            def vote(j,record,challenge,allowed):
                result=invoke(j,dict(op="vote",record=asdict(record),challenge=challenge),
                              None if allowed else "witness head mismatch")
                if allowed:
                    require(verify_vote(policy,publics,record,challenge,result)==j,"vote signer differs")
                return result
            def sweep(record,challenge,allowed):
                return {j:v for j in range(4) if (v:=vote(j,record,challenge,j in allowed)) is not None}
            def rollback(j):
                path=dirs[j]/"anchor.log"
                before=path.read_bytes()
                require(len(parse_log(before))==2,"rollback source differs")
                replace_file(path,old_log)
                require(path.read_bytes()==old_log,"rollback readback differs")
                event("supervisor-rollback",case=c.key,member=j,before_sha256=digest(before),
                      after_sha256=digest(path.read_bytes()))
            def matrix(stage,record,challenge,pool,expected):
                require(set(pool)==set(expected),"wrong available vote pool")
                for bits in product((False,True),repeat=4):
                    available=[j for j in range(4) if bits[j]]
                    selected=[pool[j] for j in available if j in pool]
                    ids=tuple(j for j in available if j in expected)
                    accepted=len(ids)>=3
                    if accepted:
                        require(certificate(policy,publics,record,challenge,selected)==ids,"certificate signer set differs")
                    else:
                        require(denied(lambda:certificate(policy,publics,record,challenge,selected)),
                                "insufficient certificate accepted")
                    rows.append(dict(case=c.key,stage=stage,record=asdict(record),challenge=challenge,
                                     available=available,signers=list(ids),accepted=accepted,
                                     authority="NONE",ack_status="UNKNOWN",production_admitted=False))
            a,b,fresh,joint,alternate=(nonce() for _ in range(5))
            fixtures.append(dict(case=c.key,artifact_prefix=f"case-{i}",repository=old.repository,
                ledger=old.ledger,binding=asdict(cp.binding),suite=cp.suite,
                domains=[p.repository_domain,p.source_domain,p.witness_domain],
                histories={n:v[0].hex() for n,v in h.items()},seals={n:asdict(w[n]) for n in ("old","new","fork")},
                old=asdict(old),new=asdict(new),fork=asdict(fork),members=list(policy.members),
                policy=policy.digest,challenges=dict(initial=a,split=b,fresh=fresh,joint=joint,alternate=alternate)))
            for j in range(4):
                invoke(j,dict(op="genesis",record=asdict(old)))
            initial=sweep(old,a,{0,1,2,3})
            matrix("initial-old",old,a,initial,{0,1,2,3})
            for j in range(4):
                advance(j,new if j<2 else fork)
            left=sweep(new,b,{0,1})
            right=sweep(fork,b,{2,3})
            matrix("honest-split-new",new,b,left,{0,1})
            matrix("honest-split-fork",fork,b,right,{2,3})
            matrix("fresh-old-denied",old,fresh,sweep(old,fresh,set()),set())
            # Retain old signatures as evidence, explicitly violate one witness's
            # nonrollback assumption. Same challenge permits a split-view test.
            rollback(2)
            advance(2,new)
            left[2]=vote(2,new,b,True)
            matrix("one-equivocator-new",new,b,left,{0,1,2})
            matrix("one-equivocator-fork",fork,b,right,{2,3})
            # A second violated nonrollback domain breaks the f=1 assumption.
            rollback(1)
            advance(1,fork)
            right[1]=vote(1,fork,b,True)
            matrix("two-equivocators-new",new,b,left,{0,1,2})
            matrix("two-equivocators-fork",fork,b,right,{1,2,3})
            # Three rolled-back witnesses can issue a genuinely fresh old
            # certificate. This is a counterexample, never a production admission.
            for j in (0,1,2):
                rollback(j)
            rolled=sweep(old,joint,{0,1,2})
            matrix("joint-rollback-old",old,joint,rolled,{0,1,2})
            old_votes=list(initial.values())
            bad=dict(old_votes[3],signature="00"*64)
            tests=(
                ("duplicate",lambda:certificate(policy,publics,old,a,[old_votes[0]]*3)),
                ("replay",lambda:certificate(policy,publics,old,alternate,old_votes)),
                ("wrong-record",lambda:certificate(policy,publics,new,a,old_votes)),
                ("invalid-extra",lambda:certificate(policy,publics,old,a,old_votes[:3]+[bad])),
                ("key-substitution",lambda:certificate(policy,publics[::-1],old,a,old_votes)),
                ("foreign-policy",lambda:certificate(Policy(policy.members[::-1],policy.scope),
                                                        publics,old,a,old_votes)),
            )
            for label,test in tests:
                require(denied(test),"certificate negative accepted: "+label)
                checks.append(dict(case=c.key,negative=label,denied=True))
            for j,d in enumerate(dirs):
                write(evidence/f"case-{i}-witness-{j}.log",(d/"anchor.log").read_bytes())
        calls=[e for e in timeline if e["kind"]=="worker"]
        require(len(fixtures)==6 and len(all_keys)==24 and len(nonces)==36 and
                len(rows)==864 and sum(r["accepted"] for r in rows)==78 and len(checks)==36 and
                len(calls)==192 and sum(e["exitcode"]==2 for e in calls)==54 and
                sum(e["request"]["op"]=="vote" and e["exitcode"]==0 for e in calls)==78 and
                sum(e["kind"]=="supervisor-rollback" for e in timeline)==30,"matrix inventory differs")
    finally:
        for name,value in (("fixtures.json",fixtures),("negatives.json",checks)):
            write(evidence/name,wire(value)+b"\n")
        for name,value in (("timeline.jsonl",timeline),("cases.jsonl",rows)):
            write(evidence/name,b"".join(wire(r)+b"\n" for r in value))
    summary=dict(commit=command("git","rev-parse","HEAD").decode().strip(),machine=os.uname().machine,
        qualification=QUALIFICATION,seeds=6,keys=24,worker_calls=192,worker_refusals=54,
        signatures=78,subset_rows=864,accepted=78,rejected=786,negative_certificates=36,
        supervisor_rollbacks=30,honest_split_cases=6,one_equivocator_cases=6,
        two_equivocator_counterexamples=6,joint_rollback_counterexamples=6,
        physical_independence=False,independent_admin=False,distributed_consensus=False,
        production_admitted=False,authority="NONE",ack_status="UNKNOWN")
    write(evidence/"summary.json",wire(summary)+b"\n")
    write(evidence/"sha256.txt","".join(digest(p.read_bytes())+"  "+p.name+"\n"
                                        for p in sorted(evidence.iterdir())).encode("ascii"))
    print(json.dumps(summary,sort_keys=True))


if __name__=="__main__":
    require(sys.platform=="linux" and os.getuid()!=0 and os.environ.get("GITHUB_ACTIONS")=="true" and
            os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted","hosted Linux only")
    p=argparse.ArgumentParser()
    p.add_argument("--worker",type=Path)
    p.add_argument("--output",type=Path)
    args=p.parse_args()
    base=Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    require((args.worker is None)!=(args.output is None),"choose one mode")
    if args.worker is not None:
        root=args.worker.resolve(strict=True)
        require(base in root.parents,"unsafe worker path")
        try:
            sys.stdout.buffer.write(wire(worker(root,sys.stdin.buffer.read(4097))))
        except InvalidIntent as exc:
            print(str(exc),file=sys.stderr)
            sys.exit(2)
    else:
        require(args.output.parent.resolve()==base and not args.output.exists(),"unsafe evidence output")
        args.output.mkdir()
        with tempfile.TemporaryDirectory(prefix="chunkshift-quorum-",dir=base) as tmp:
            run(Path(tmp),args.output)
