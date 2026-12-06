"""R1-C.3c.6c.7b: real majority loss with a live isolated former leader."""
import argparse
from dataclasses import asdict,replace
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

from run_etcd_failover import Cluster,credentials,RELEASE
from run_etcd_witness import command,write,tls,record,denied
from checkpoint_provider import wire
from durable_trust import admit
from durable_trust_corpus import fixture,provision,witnesses,reference_seal
from etcd_witness import Channel,Client,Snapshot,bootstrap,b64,seal
from etcd_majority_loss import unavailable,isolated_status
from intent_model import InvalidIntent
from recovery_proposal import require
from recovery_proposal_corpus import seeds,requested

QUALIFICATION="ETCD_MAJORITY_LOSS_ONLY"


def observe(cluster,node,prior,stage):
    args=[str(cluster.ctl),"--endpoints="+cluster.endpoints[node],
          "--cacert="+str(cluster.root/"ca.crt"),"--cert="+str(cluster.root/"client.crt"),
          "--key="+str(cluster.root/"client.key"),"--dial-timeout=2s",
          "--command-timeout=2s","--write-out=json","endpoint","status"]
    deadline=time.monotonic()+60
    for attempt in range(60):
        require(cluster.processes[node].poll() is None,"survivor died")
        if time.monotonic()>=deadline:
            break
        result=subprocess.run(args,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=15)
        require(len(result.stdout)<=65536 and len(result.stderr)<=65536,"status extent")
        detail=dict(stage=stage,node=node,attempt=attempt,argv=args,
            stdout=result.stdout.decode("utf-8"),stderr=result.stderr.decode("utf-8"),
            exitcode=result.returncode,accepted=False)
        try:
            require(result.returncode==0,"diagnostic failed")
            row=isolated_status(result.stdout,prior)
            detail.update(accepted=True,member=row)
        except InvalidIntent as exc:
            detail["error"]=str(exc)
        cluster.event("isolated-status",**detail)
        if detail["accepted"]:
            return row
        time.sleep(.2)
    raise InvalidIntent("bounded isolated status timeout")


def refuse(cluster,node,stage,operation,request,call):
    require(cluster.processes[node].poll() is None and
            all(p.poll()==-signal.SIGKILL for i,p in cluster.processes.items() if i!=node),
            "not a live isolated voter")
    events=[]
    ch=Channel(cluster.ports[node],tls(cluster.root),events)
    cl=Client(ch,cluster.cluster)
    result=None
    started=time.monotonic_ns()
    try:
        # A normal False return is not a consensus refusal. No retry.
        require(denied(lambda:call(cl)),"isolated client returned a normal result")
        result=unavailable(events,"/v3/kv/"+operation,request)
        require(cluster.processes[node].poll() is None,"survivor exited during request")
        return result
    finally:
        cluster.event("gateway",node=node,stage=stage,operation=operation,events=events,
            verdict=result,elapsed_ns=time.monotonic_ns()-started)


def cas_request(expected,new):
    key=b64(expected.key.encode("ascii"))
    return dict(compare=[dict(key=key,target="MOD",result="EQUAL",
        mod_revision=str(expected.revision)),dict(key=key,target="VALUE",result="EQUAL",
        value=seal(expected.witness))],success=[dict(request_put=dict(key=key,
        value=seal(new)))],failure=[])


def run(binary,ctl,root,evidence):
    credentials(root,evidence)
    # etcd uses a flag; etcdctl v3 uses a subcommand.
    for name,exe,arg,label in (("etcd",binary,"--version",b"etcd Version: "),
                              ("etcdctl",ctl,"version",b"etcdctl version: ")):
        try:
            version=command(exe,arg)
        except subprocess.CalledProcessError as exc:
            write(evidence/(name+"-version.txt"),exc.stdout or b"")
            write(evidence/(name+"-version.stderr.txt"),exc.stderr or b"")
            raise
        write(evidence/(name+"-version.txt"),version)
        require([line for line in version.splitlines() if line.startswith(label)]==
                [label+RELEASE.encode("ascii")],"wrong pinned binary version: "+name)
    timeline=[];rows=[];inputs=[];pending=[]
    cluster=Cluster(binary,ctl,root,evidence,timeline)
    rev=1
    try:
        cluster.start()
        initial,old_leader=cluster.status("initial",(0,1,2),rev)
        prefix="/chunkshift-lab/"+cluster.token
        def read(node,stage,key,want,revision):
            actual=cluster.request(node,stage,"range",revision,lambda c,ch:c.read(key))
            require(actual==want,"linearizable seal read differs: "+stage)
        for i,c in enumerate(seeds()):
            cp,h,images,sources=fixture(c)
            p=provision(cp,"independent");w=witnesses(p,h)
            fork=reference_seal(p,2,h["fork"][0])
            key=prefix+f"/{i}/main";race=prefix+f"/{i}/race"
            inputs.append(dict(case=c.key,scope=requested(c).name,
                repository=cp.identity.repository.hex(),ledger=cp.identity.ledger.hex(),
                binding=asdict(cp.binding),suite=cp.suite,domains=[p.repository_domain,
                p.source_domain,p.witness_domain],histories={k:v[0].hex() for k,v in h.items()},
                seals=dict(old=asdict(w["old"]),new=asdict(w["new"]),fork=asdict(fork))))
            olds=[]
            for k in (key,race):
                read(old_leader,"before-genesis",k,None,rev)
                rev+=1
                require(cluster.request(old_leader,"genesis","txn",rev,
                    lambda cl,ch:bootstrap(ch,cluster.cluster,k,w["old"])) is True,
                    "genesis refused")
                old=Snapshot(k,w["old"],rev,rev,1)
                read(old_leader,"genesis-readback",k,old,rev)
                olds.append(old)
            old_main,old_race=olds
            rev+=1
            require(cluster.request(old_leader,"before-cut-cas","txn",rev,
                lambda cl,ch:cl.cas(old_main,w["new"])) is True,"pre-cut CAS refused")
            main=Snapshot(key,w["new"],rev,old_main.created,2)
            pending.append(dict(case=c,p=p,w=w,fork=fork,images=images,sources=sources,
                                old_main=old_main,race_old=old_race,main=main))
        require(rev==19 and len(pending)==6,"pre-cut inventory")
        for item in pending:
            for node in range(3):
                for key in ("main","race_old"):
                    snap=item[key]
                    read(node,"before-cut-read",snap.key,snap,rev)
        before,leader=cluster.status("before-cut",(0,1,2),rev,prior=initial)
        require(leader==old_leader,"leader changed before cut")
        # Keep the actual leader alive. No writes in flight at either cut.
        followers=tuple(i for i in range(3) if i!=leader)
        for node in followers:
            cluster.kill(node,"majority-cut")
        prior=before[leader]
        isolated=observe(cluster,leader,prior,"after-majority-cut")
        for item in pending:
            for key in ("main","race_old"):
                snap=item[key]
                require(refuse(cluster,leader,"isolated-read","range",
                    dict(key=b64(snap.key.encode("ascii")),serializable=False),
                    lambda cl:cl.read(snap.key))=="UNAVAILABLE","trusted isolated read")
            for stage,expected,new in (
                ("isolated-current-cas",item["race_old"],item["w"]["new"]),
                ("isolated-stale-cas",item["old_main"],item["fork"])):
                require(refuse(cluster,leader,stage,"txn",cas_request(expected,new),
                    lambda cl:cl.cas(expected,new))=="UNKNOWN","isolated CAS verdict")
            # No current trusted seal: never invoke the advisory outcome path.
            require(denied(lambda:admit(replace(item["p"],independent=False),
                item["sources"]["new"],item["main"].witness)),"same-host admission")
            rows.append(dict(case=item["case"].key,main=record(item["main"]),
                old_main=record(item["old_main"]),race=record(item["race_old"]),
                isolated_reads=2,current_cas="UNKNOWN",stale_cas="UNKNOWN",
                trusted_seal=False,proposal_issued=False,production_admitted=False,
                authority="NONE",ack_status="UNKNOWN"))
        final=observe(cluster,leader,prior,"after-isolated-requests")
        require(final["term"]>=isolated["term"] and
                final["committed"]>=isolated["committed"] and
                final["applied"]>=isolated["applied"],"isolated diagnostics regressed")
        cluster.kill(leader,"teardown")
    finally:
        cluster.cleanup()
        write(evidence/"timeline.jsonl",b"".join(wire(r)+b"\n" for r in timeline))
        write(evidence/"cases.jsonl",b"".join(wire(r)+b"\n" for r in rows))
        write(evidence/"fixtures.json",wire(inputs)+b"\n")
    gateway=[r for r in timeline if r["kind"]=="gateway"]
    post=[r for r in gateway if r["stage"].startswith("isolated-")]
    pre=[r for r in gateway if not r["stage"].startswith("isolated-")]
    exits=[r for r in timeline if r["kind"]=="exit"]
    require(len(rows)==6 and len(pre)==78 and len(post)==24 and
        sum(r["operation"]=="range" for r in pre)==60 and
        sum(r["operation"]=="txn" for r in pre)==18 and
        all(r["events"][0]["status"]==200 for r in pre) and
        sum(r["verdict"]=="UNAVAILABLE" for r in post)==12 and
        sum(r["verdict"]=="UNKNOWN" for r in post)==12 and
        len(exits)==3 and all(r["exitcode"]==-signal.SIGKILL for r in exits) and
        sorted(r["reason"] for r in exits)==["majority-cut","majority-cut","teardown"],
        "majority loss inventory differs")
    summary=dict(commit=command("git","rev-parse","HEAD").decode().strip(),
        machine=os.uname().machine,qualification=QUALIFICATION,release=RELEASE,
        seeds=len(rows),cluster=cluster.cluster,former_leader=leader,cut_nodes=list(followers),
        initial_voters=3,surviving_voters=1,before_revision=19,
        diagnostic_revision=final["revision"],genesis_success=12,pre_cut_cas=6,
        pre_cut_range_success=60,isolated_read_refusals=12,unknown_cas=12,
        gateway_events=len(gateway),post_cut_success=0,proposal_issued=False,
        production_admitted=False,authority="NONE",ack_status="UNKNOWN",
        independent_domain=False,qualified_backend=False,physical_durability=False,
        lost_reply_tested=False,quorum_loss_tested=True,rejoin_tested=False)
    write(evidence/"summary.json",wire(summary)+b"\n")
    files=sorted(p for p in evidence.iterdir() if p.is_file())
    write(evidence/"sha256.txt","".join(hashlib.sha256(p.read_bytes()).hexdigest()+
                    "  "+p.name+"\n" for p in files).encode("ascii"))
    print(json.dumps(summary,sort_keys=True))


if __name__=="__main__":
    require(sys.platform=="linux" and os.getuid()!=0 and
            os.environ.get("GITHUB_ACTIONS")=="true" and
            os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted","hosted Linux only")
    parser=argparse.ArgumentParser()
    parser.add_argument("--binary",type=Path,required=True)
    parser.add_argument("--ctl",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    root=Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    binary=args.binary.resolve(strict=True);ctl=args.ctl.resolve(strict=True)
    require(root in binary.parents and root in ctl.parents and binary.parent==ctl.parent and
            args.output.parent.resolve()==root and not args.output.exists(),"unsafe lab paths")
    args.output.mkdir()
    with tempfile.TemporaryDirectory(prefix="chunkshift-etcd-majority-loss-",dir=root) as tmp:
        run(binary,ctl,Path(tmp),args.output)
