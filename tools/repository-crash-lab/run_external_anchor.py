"""Physical selective rollback experiment, NOT independent physical domains."""
import argparse
from dataclasses import asdict, replace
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
from checkpoint_provider import wire, parse, shape
from durable_trust import Stored, Witness
from durable_trust_corpus import fixture, provision, witnesses, reference_seal
from recovery_proposal_corpus import seeds
from external_anchor import (Record, ZERO, transition, record_digest, decode_record, parse_log,
                             payload, signature, verify, gates, check, quorum_bounds)
from intent_model import InvalidIntent
from recovery_proposal import require

QUALIFICATION = "EXTERNAL_ANCHOR_SELECTIVE_ROLLBACK_ONLY"


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def replace_file(path, raw):
    require(type(raw) is bytes and len(raw) <= 32768, "file extent")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    try:
        os.replace(temp,path)
        sync_dir(path.parent)
        require(path.read_bytes()==raw, "replacement readback differs")
    finally:
        temp.unlink(missing_ok=True)


def worker(root, raw):
    """Sequential owner process, no concurrent writers or automatic genesis."""
    request = parse(raw)
    require(type(request) is dict and request.get("op") in ("genesis","advance","read"),"invalid anchor op")
    path = root/"anchor.log"
    op = request["op"]
    if op == "genesis":
        shape(request,("op","record"))
        r = decode_record(request["record"])
        transition(None,r)
        require(not path.exists(),"anchor already initialized")
        with path.open("xb") as f:
            f.write(wire(asdict(r))+b"\n")
            f.flush()
            os.fsync(f.fileno())
        sync_dir(root)
        return dict(record=asdict(r))
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= 32768,
            "anchor unavailable")
    records = parse_log(path.read_bytes())
    old = records[-1]
    if op == "advance":
        shape(request,("op","expected","record"))
        require(request["expected"]==record_digest(old) and len(records)<8,"anchor CAS conflict")
        r = decode_record(request["record"])
        transition(old,r)
        with path.open("ab") as f:
            f.write(wire(asdict(r))+b"\n")
            f.flush()
            os.fsync(f.fileno())
        require(parse_log(path.read_bytes())==records+[r],"anchor append readback differs")
        return dict(record=asdict(r))
    shape(request,("op","challenge"))
    challenge = request["challenge"]
    return dict(record=asdict(old),challenge=challenge,
                signature=signature(root/"private.pem",payload(old,challenge)).hex())


def run(root, evidence):
    timeline, fixtures, rows, quorum = [], [], [], []
    challenges = set()
    public_keys = set()

    def nonce():
        value = secrets.token_hex(32)
        require(value not in challenges and value != ZERO,"challenge collision")
        challenges.add(value)
        return value
    def event(kind, **fields):
        timeline.append(dict(sequence=len(timeline),kind=kind,**fields))

    def invoke(case, anchor, request, expect=None):
        raw = wire(request)
        proc = subprocess.Popen([sys.executable,"-B",str(Path(__file__).resolve()),"--worker",str(anchor)],
                                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        try:
            stdout, stderr = proc.communicate(raw,timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            raise
        require(len(stdout)<=4096 and len(stderr)<=1024,"worker output extent")
        event("worker",case=case,pid=proc.pid,request=request,exitcode=proc.returncode,
              stdout=stdout.decode("ascii"),stderr=stderr.decode("ascii"))
        if expect is not None:
            require(proc.returncode==2 and stdout==b"" and stderr==expect.encode()+b"\n","wrong worker refusal")
            return None
        require(proc.returncode==0 and stderr==b"","anchor worker failed")
        return parse(stdout)

    def fresh(case, anchor, public):
        challenge = nonce()
        proof = invoke(case,anchor,dict(op="read",challenge=challenge))
        return proof, verify(public,proof,challenge)

    write(evidence/"openssl-version.txt",command("openssl","version"))
    try:
        for i,c in enumerate(seeds()):
            prefix = f"case-{i}"
            cp,h,images,sources=fixture(c)
            p=provision(cp,"independent")
            w=witnesses(p,h)
            w["fork"]=reference_seal(p,2,h["fork"][0])
            cluster=secrets.token_hex(32)
            old=Record(cp.identity.repository.hex(),cp.identity.ledger.hex(),p.witness_domain,
                       cluster,1,1,w["old"].commitment,ZERO)
            new=replace(old,generation=2,fence=2,commitment=w["new"].commitment,previous=record_digest(old))
            case_root=root/prefix
            case_root.mkdir()
            anchor=case_root/"anchor"
            anchor.mkdir(mode=0o700)
            local=case_root/"local"
            local.mkdir()
            private=anchor/"private.pem"
            public=anchor/"public.pem"
            command("openssl","genpkey","-algorithm","ED25519","-out",str(private))
            private.chmod(0o600)
            command("openssl","pkey","-in",str(private),"-pubout","-out",str(public))
            public_bytes = public.read_bytes()
            require(public_bytes not in public_keys,"anchor key collision")
            public_keys.add(public_bytes)
            write(evidence/(prefix+"-public.pem"),public_bytes)
            log=anchor/"anchor.log"
            invoke(c.key,anchor,dict(op="read",challenge=nonce()),expect="anchor unavailable")
            require(invoke(c.key,anchor,dict(op="genesis",record=asdict(old)))==dict(record=asdict(old)),"genesis differs")
            old_log=log.read_bytes()
            old_proof, old_read=fresh(c.key,anchor,public)
            require(old_read==old,"old anchor differs")
            require(invoke(c.key,anchor,dict(op="advance",expected=record_digest(old),record=asdict(new)))==
                    dict(record=asdict(new)),"advance differs")
            new_log=log.read_bytes()
            require(parse_log(new_log)==[old,new],"anchor history differs")
            invoke(c.key,anchor,dict(op="advance",expected=record_digest(old),record=asdict(new)),expect="anchor CAS conflict")
            invoke(c.key,anchor,dict(op="genesis",record=asdict(old)),expect="anchor already initialized")
            require(log.read_bytes()==new_log,"negative request mutated anchor")
            write(evidence/(prefix+"-current.log"),new_log)
            write(evidence/(prefix+"-old.log"),old_log)
            fixtures.append(dict(case=c.key,artifact_prefix=prefix,repository=old.repository,ledger=old.ledger,binding=asdict(cp.binding),
                suite=cp.suite,domains=[p.repository_domain,p.source_domain,p.witness_domain],
                histories={n:v[0].hex() for n,v in h.items()},seals={n:asdict(w[n]) for n in ("old","new","fork")},
                cluster=cluster,old=asdict(old),new=asdict(new)))

            def install(repo,source,witness):
                for name,state in (("repository",repo),("source",source)):
                    replace_file(local/name,wire(dict(generation=sources[state].generation,
                                                      history=sources[state].history.hex())))
                replace_file(local/"witness",wire(asdict(w[witness])))
                def stored(name):
                    value=parse((local/name).read_bytes())
                    shape(value,("generation","history"))
                    return Stored(value["generation"],bytes.fromhex(value["history"]))
                actual=decode_witness(parse((local/"witness").read_bytes()))
                return stored("repository"),stored("source"),actual

            def observe(label, repo, source, witness, candidate_cluster, fence, *, anchor_rolled=False):
                local_values=install(repo,source,witness)
                proof, current=fresh(c.key,anchor,public)
                require(current==(old if anchor_rolled else new),"unexpected fresh anchor")
                actual=gates(p,*local_values,candidate_cluster,fence,current)
                match=all(actual.values())
                require(denied(lambda:check(p,*local_values,candidate_cluster,fence,current)) is not match,
                        "gate verdict differs")
                expected=dict(context=True,cluster=candidate_cluster==cluster,fence=fence==current.fence,
                              repository=repo==("old" if anchor_rolled else "new"),
                              source=source==("old" if anchor_rolled else "new"),
                              witness=witness==("old" if anchor_rolled else "new"))
                require(actual==expected,"independent expected gate vector differs")
                require(log.read_bytes()==(old_log if anchor_rolled else new_log),"anchor unexpectedly changed")
                row=dict(case=c.key,label=label,repository=repo,source=source,witness=witness,
                    candidate_cluster=candidate_cluster,fence=fence,anchor_rolled=anchor_rolled,
                    local_bytes={n:(local/n).read_bytes().hex() for n in ("repository","source","witness")},
                    proof=proof,gates=actual,conditional_match=match,production_admitted=False,
                    authority="NONE",ack_status="UNKNOWN")
                rows.append(row)
                event("observation",case=c.key,label=label)

            for repo,source,witness in product(("old","new"),repeat=3):
                observe("selective",repo,source,witness,cluster,2)
            observe("fork","fork","fork","fork",cluster,2)
            other=secrets.token_hex(32)
            require(other!=cluster,"cluster collision")
            observe("foreign-cluster","new","new","new",other,2)
            observe("stale-fence","new","new","new",cluster,1)
            challenge=nonce()
            require(denied(lambda:verify(public,old_proof,challenge)),"old proof replayed")
            tampered=dict(old_proof,challenge=challenge)
            require(denied(lambda:verify(public,tampered,challenge)),"relabelled proof accepted")
            event("proof-negatives",case=c.key,old_proof=old_proof,fresh_challenge=challenge,
                  replay_denied=True,relabeled_denied=True)
            # Negative control: rollback the anchor too, retaining its signing key.
            # Fresh challenge then cannot distinguish old truth from joint rollback.
            replace_file(log,old_log)
            event("anchor-replacement",case=c.key,stage="rollback",before=hashlib.sha256(new_log).hexdigest(),
                  after=hashlib.sha256(log.read_bytes()).hexdigest())
            observe("joint-anchor-rollback","old","old","old",cluster,1,anchor_rolled=True)
            replace_file(log,new_log)
            event("anchor-replacement",case=c.key,stage="restore-control",before=hashlib.sha256(old_log).hexdigest(),
                  after=hashlib.sha256(log.read_bytes()).hexdigest())
            require(fresh(c.key,anchor,public)[1]==new,"anchor repair control differs")
        for n in range(1,9):
            for q in range(1,n+1):
                for f in range(n):
                    quorum.append(dict(n=n,q=q,f=f,**quorum_bounds(n,q,f)))
        require(len(fixtures)==6 and len(rows)==72 and len(quorum)==204 and
                len(challenges)==96 and len(public_keys)==6,"matrix inventory")
        require(sum(r["conditional_match"] for r in rows)==12 and
                sum(r["anchor_rolled"] and r["conditional_match"] for r in rows)==6 and
                sum(not r["anchor_rolled"] and not r["conditional_match"] for r in rows)==60,"matrix verdicts")
        workers=[e for e in timeline if e["kind"]=="worker"]
        require(len(workers)==114 and sum(e["exitcode"]==2 for e in workers)==18 and
                sum(e["exitcode"]==0 for e in workers)==96,"worker inventory")
    finally:
        for name,value in (("fixtures.json",fixtures),("quorum.json",quorum)):
            write(evidence/name,wire(value)+b"\n")
        for name,value in (("timeline.jsonl",timeline),("cases.jsonl",rows)):
            write(evidence/name,b"".join(wire(r)+b"\n" for r in value))
    summary=dict(commit=command("git","rev-parse","HEAD").decode().strip(),machine=os.uname().machine,
        qualification=QUALIFICATION,seeds=6,observations=72,selective=48,conditional_matches=12,
        retained_anchor_denials=60,joint_rollback_matches=6,worker_calls=114,worker_refusals=18,
        replay_denials=12,unique_challenges=96,quorum_rows=204,physical_independence=False,qualified_backend=False,
        recovery_authority=False,production_admitted=False,authority="NONE",ack_status="UNKNOWN")
    write(evidence/"summary.json",wire(summary)+b"\n")
    write(evidence/"sha256.txt","".join(hashlib.sha256(p.read_bytes()).hexdigest()+"  "+p.name+"\n"
           for p in sorted(evidence.iterdir())).encode("ascii"))
    print(json.dumps(summary,sort_keys=True))


def decode_witness(value):
    shape(value,("domain","generation","commitment"))
    return Witness(**value)


if __name__=="__main__":
    require(sys.platform=="linux" and os.getuid()!=0 and os.environ.get("GITHUB_ACTIONS")=="true" and
            os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted","hosted Linux only")
    parser=argparse.ArgumentParser()
    parser.add_argument("--worker",type=Path)
    parser.add_argument("--output",type=Path)
    args=parser.parse_args()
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
        require(args.output.parent.resolve()==base and not args.output.exists(),"unsafe output")
        args.output.mkdir()
        with tempfile.TemporaryDirectory(prefix="chunkshift-external-anchor-",dir=base) as tmp:
            run(Path(tmp),args.output)
