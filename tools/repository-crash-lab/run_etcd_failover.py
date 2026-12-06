"""R1-C.3c.6c.7a actual three-voter leader process failure, hosted Linux only."""
import argparse
from dataclasses import asdict,replace
import hashlib
import json
import os
from pathlib import Path
import secrets
import signal
import socket
import subprocess
import sys
import tempfile
import time

# Reuse accepted exact KV protocol, trusted fixture and TLS channel.
from run_etcd_witness import command,write,tls,record,denied
from checkpoint_provider import wire
from durable_trust import admit
from durable_trust_corpus import fixture,provision,witnesses,reference_seal,outcome
from etcd_witness import Channel,Client,Snapshot,bootstrap,header
from etcd_failover import RELEASE,parse_status,agreement
from intent_model import InvalidIntent
from recovery_proposal import require
from recovery_proposal_corpus import seeds,requested

QUALIFICATION="ETCD_LEADER_FAILOVER_ONLY"
NAMES=("witness-0","witness-1","witness-2")


def credentials(root,evidence):
    # Separate peer trust root and per-member leaves. The accepted gateway
    # requires a clientAuth-only internal client, not the serverAuth leaf.
    def ca(name):
        command("openssl","req","-x509","-newkey","rsa:2048","-nodes","-days","2",
                "-subj","/CN="+name,"-keyout",name+".key","-out",name+".crt",
                "-addext","basicConstraints=critical,CA:TRUE","-addext",
                "keyUsage=critical,keyCertSign,cRLSign",cwd=root)
    def leaf(name,issuer,eku,purposes,san=False):
        command("openssl","req","-newkey","rsa:2048","-nodes","-subj","/CN="+name,
                "-keyout",name+".key","-out",name+".csr",cwd=root)
        (root/(name+".ext")).write_text(
            ("subjectAltName=IP:127.0.0.1\n" if san else "")+
            "extendedKeyUsage="+eku+"\n",encoding="ascii")
        command("openssl","x509","-req","-in",name+".csr","-CA",issuer+".crt",
                "-CAkey",issuer+".key","-CAcreateserial","-out",name+".crt",
                "-days","2","-sha256","-extfile",name+".ext",cwd=root)
        for purpose in purposes:
            command("openssl","verify","-CAfile",issuer+".crt","-purpose",purpose,
                    name+".crt",cwd=root)
    ca("ca")
    ca("peer-ca")
    leaf("client","ca","clientAuth",("sslclient",))
    for name in NAMES:
        leaf(name+"-server","ca","serverAuth",("sslserver",),True)
        leaf(name+"-gateway","ca","clientAuth",("sslclient",),True)
        leaf(name+"-peer","peer-ca","serverAuth,clientAuth",("sslserver","sslclient"),True)
    # The peer root must not trust the external application client.
    wrong=subprocess.run(["openssl","verify","-CAfile","peer-ca.crt","-purpose",
                          "sslclient","client.crt"],cwd=root,stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE,timeout=30)
    require(wrong.returncode!=0,"client unexpectedly trusted by peer CA")
    for p in sorted(root.glob("*.crt")):
        write(evidence/p.name,p.read_bytes())


def allocate_ports():
    sockets=[]
    try:
        for _ in range(6):
            s=socket.socket()
            sockets.append(s)
            s.bind(("127.0.0.1",0))
        result=tuple(s.getsockname()[1] for s in sockets)
        require(len(set(result))==6,"duplicate lab port")
        return result
    finally:
        for s in sockets:
            s.close()


class Cluster:
    def __init__(self,binary,ctl,root,evidence,timeline):
        self.binary,self.ctl,self.root,self.evidence=binary,ctl,root,evidence
        self.timeline=timeline
        self.token=secrets.token_hex(16)
        p=allocate_ports()
        self.endpoints=tuple(f"https://127.0.0.1:{port}" for port in p[:3])
        self.ports=p[:3]
        self.peers=tuple(f"https://127.0.0.1:{port}" for port in p[3:])
        self.processes={}
        self.members={}
        self.cluster=None
        self.term=None

    def event(self,kind,**values):
        self.timeline.append(dict(sequence=len(self.timeline),kind=kind,**values))

    def start(self):
        initial=",".join(f"{n}={p}" for n,p in zip(NAMES,self.peers))
        for i,name in enumerate(NAMES):
            def path(suffix):
                return str(self.root/(name+suffix))
            args=[str(self.binary),"--name",name,"--data-dir",str(self.root/name),
                "--listen-client-urls",self.endpoints[i],
                "--advertise-client-urls",self.endpoints[i],
                "--listen-peer-urls",self.peers[i],"--initial-advertise-peer-urls",self.peers[i],
                "--initial-cluster",initial,"--initial-cluster-state","new",
                "--initial-cluster-token",self.token,
                "--cert-file",path("-server.crt"),"--key-file",path("-server.key"),
                "--client-cert-file",path("-gateway.crt"),"--client-key-file",path("-gateway.key"),
                "--trusted-ca-file",str(self.root/"ca.crt"),"--client-cert-auth=true",
                "--peer-cert-file",path("-peer.crt"),"--peer-key-file",path("-peer.key"),
                "--peer-trusted-ca-file",str(self.root/"peer-ca.crt"),
                "--peer-client-cert-auth=true"]
            with (self.evidence/(name+".log")).open("xb") as f:
                proc=subprocess.Popen(args,stdout=f,stderr=subprocess.STDOUT,cwd=self.root,close_fds=True)
            self.processes[i]=proc
            self.event("start",node=i,pid=proc.pid,argv=args)
        require(len({p.pid for p in self.processes.values()})==3,"process identity collision")

    def kill(self,node,reason):
        proc=self.processes[node]
        require(proc.poll() is None,"owned member not alive")
        proc.kill()
        code=proc.wait(timeout=30)
        self.event("exit",node=node,pid=proc.pid,reason=reason,exitcode=code)
        require(code==-signal.SIGKILL,"wrong member cut result")

    def cleanup(self):
        for i,p in self.processes.items():
            if p.poll() is None:
                p.kill()
                code=p.wait(timeout=30)
                self.event("exit",node=i,pid=p.pid,reason="cleanup",exitcode=code)
            elif not any(r["kind"]=="exit" and r["node"]==i for r in self.timeline):
                self.event("exit",node=i,pid=p.pid,reason="unexpected",exitcode=p.returncode)

    def status(self,stage,nodes,revision,prior=None,removed=None):
        endpoints=tuple(self.endpoints[i] for i in nodes)
        args=[str(self.ctl),"--endpoints="+",".join(endpoints),
              "--cacert="+str(self.root/"ca.crt"),"--cert="+str(self.root/"client.crt"),
              "--key="+str(self.root/"client.key"),"--dial-timeout=2s",
              "--command-timeout=2s","--write-out=json","endpoint","status"]
        # Poll ONLY read-only maintenance diagnostics; never replay a KV CAS
        # or use status alone to establish the freshness of a seal.
        deadline=time.monotonic()+60
        for attempt in range(60):
            require(all(self.processes[i].poll() is None for i in nodes),"live member exited")
            if time.monotonic()>=deadline:
                break
            result=subprocess.run(args,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=15)
            raw=result.stdout
            require(len(raw)<=65536 and len(result.stderr)<=65536,"status extent")
            detail=dict(stage=stage,nodes=list(nodes),argv=args,attempt=attempt,
                        stdout=raw.decode("utf-8"),stderr=result.stderr.decode("utf-8"),
                        exitcode=result.returncode,accepted=False)
            try:
                require(result.returncode==0,"status command failed")
                rows=parse_status(raw,endpoints)
                leader=agreement(rows,revision=revision,prior=prior,removed=removed)
                detail.update(accepted=True,members=[asdict(m) for m in rows])
                self.cluster=rows[0].cluster
                self.term=rows[0].term
                self.members.update({i:m.member for i,m in zip(nodes,rows)})
                self.event("status",**detail)
                return rows,next(i for i in nodes if self.members[i]==leader)
            except InvalidIntent as exc:
                detail["error"]=str(exc)
                self.event("status",**detail)
                time.sleep(.2)
        raise InvalidIntent("bounded status agreement timeout: "+stage)

    def request(self,node,stage,operation,revision,call,*,unavailable=False):
        events=[]
        channel=Channel(self.ports[node],tls(self.root),events)
        client=Client(channel,self.cluster)
        try:
            if unavailable:
                require(self.processes[node].poll()==-signal.SIGKILL and
                        denied(lambda: call(client,channel)),"dead leader admitted read")
                require(len(events)==1 and events[0]["status"] is None and
                        events[0]["response"] is None and "error" in events[0],
                        "missing actual dead-endpoint transport refusal")
                return None
            require(self.processes[node].poll() is None,"selected member not alive")
            result=call(client,channel)
            require(len(events)==1 and events[0]["status"]==200,"unexpected KV call inventory")
            raw=json.loads(events[0]["response"])
            _,actual_revision=header(raw["header"],self.cluster)
            require(actual_revision==revision and int(raw["header"]["member_id"])==self.members[node]
                    and int(raw["header"]["raft_term"])==self.term,
                    "KV reply endpoint, term or revision differs")
            return result
        finally:
            self.event("gateway",node=node,stage=stage,operation=operation,events=events)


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
        def snapshot_all(stage,nodes,expected_revision,final=False):
            for i,item in enumerate(pending):
                for node in nodes:
                    read(node,stage,item["main"].key,item["main"],expected_revision)
                    race=item["race_new"] if final else item["race_old"]
                    read(node,stage,race.key,race,expected_revision)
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
        snapshot_all("before-cut-read",(0,1,2),rev)
        before,leader=cluster.status("before-cut",(0,1,2),rev,prior=initial)
        require(leader==old_leader,"leader changed before cut")
        # No in-flight writes: this slice proves survival of completed CAS,
        # not lost replies or outcomes of requests concurrent with a crash.
        cluster.kill(old_leader,"leader-cut")
        cluster.request(old_leader,"dead-leader","range",rev,
                        lambda cl,ch:cl.read(pending[0]["main"].key),unavailable=True)
        survivors=tuple(i for i in range(3) if i!=old_leader)
        after,new_leader=cluster.status("after-cut",survivors,rev,prior=before,
                                        removed=cluster.endpoints[old_leader])
        snapshot_all("after-cut-read",survivors,rev)
        for item in pending:
            old_main,old_race=item["old_main"],item["race_old"]
            w,fork=item["w"],item["fork"]
            require(cluster.request(new_leader,"stale-main","txn",rev,
                        lambda cl,ch:cl.cas(old_main,fork)) is False,
                        "old leader's superseded CAS accepted")
            rev+=1
            require(cluster.request(new_leader,"after-cut-cas","txn",rev,
                        lambda cl,ch:cl.cas(old_race,w["new"])) is True,
                        "unchanged pre-cut witness CAS refused")
            race_new=Snapshot(old_race.key,w["new"],rev,old_race.created,2)
            item["race_new"]=race_new
            require(cluster.request(new_leader,"stale-race","txn",rev,
                        lambda cl,ch:cl.cas(old_race,fork)) is False,
                        "superseded post-cut CAS accepted")
        require(rev==25,"post-cut revision differs")
        snapshot_all("after-cas-read",survivors,rev,final=True)
        final,leader=cluster.status("after-cas",survivors,rev,prior=after)
        require(leader==new_leader,"second election during test")
        for item in pending:
            c,p=item["case"],item["p"]
            # Use actual readback-validated seals, but no production trust
            # promotion: all three members are in the same rollback domain.
            current=item["main"].witness
            require(denied(lambda:admit(replace(p,independent=False),item["sources"]["new"],
                                        current)),"same-host deployment admitted")
            result=outcome(p,item["sources"]["new"],current,item["images"]["new"],requested(c))
            require(result==dict(admitted=True,issued=True,validated=True,replay_denied=True,
                                authority="NONE",ack_status="UNKNOWN"),
                    "conditional review differs")
            rows.append(dict(case=c.key,old_main=record(item["old_main"]),
                old_race=record(item["race_old"]),main=record(item["main"]),
                race=record(item["race_new"]),before_reads=6,after_cut_reads=4,
                after_cas_reads=4,stale_denied=2,conditional_review=result,
                production_admitted=False,authority="NONE",ack_status="UNKNOWN"))
        for node in survivors:
            cluster.kill(node,"teardown")
    finally:
        cluster.cleanup()
        write(evidence/"timeline.jsonl",b"".join(wire(r)+b"\n" for r in timeline))
        write(evidence/"cases.jsonl",b"".join(wire(r)+b"\n" for r in rows))
        write(evidence/"fixtures.json",wire(inputs)+b"\n")
    gateway=[r for r in timeline if r["kind"]=="gateway"]
    txn=[r for r in gateway if r["operation"]=="txn"]
    reads=[r for r in gateway if r["operation"]=="range"]
    successful=sum(json.loads(r["events"][0]["response"]).get("succeeded",False) is True for r in txn)
    exits=[r for r in timeline if r["kind"]=="exit"]
    require(len(rows)==6 and len(gateway)==145 and len(txn)==36 and successful==24 and
            len(reads)==109 and sum(r["events"][0]["status"]==200 for r in reads)==108 and
            len(exits)==3 and all(r["exitcode"]==-signal.SIGKILL for r in exits) and
            sorted(r["reason"] for r in exits)==["leader-cut","teardown","teardown"],
            "final event inventory differs")
    summary=dict(commit=command("git","rev-parse","HEAD").decode().strip(),
        machine=os.uname().machine,qualification=QUALIFICATION,release=RELEASE,seeds=len(rows),
        cluster=cluster.cluster,old_leader=old_leader,new_leader=new_leader,
        old_term=before[0].term,new_term=after[0].term,initial_voters=3,surviving_voters=2,
        before_revision=19,final_revision=rev,genesis_success=12,pre_cut_cas=6,post_cut_cas=6,
        refused_cas=len(txn)-successful,gateway_events=len(gateway),range_success=108,
        dead_leader_refusal=1,pre_cut_reads=36,post_cut_reads=24,final_reads=24,
        conditional_reviews=len(rows),production_admitted=False,authority="NONE",ack_status="UNKNOWN",
        independent_domain=False,qualified_backend=False,physical_durability=False,
        lost_reply_tested=False,quorum_loss_tested=False,rejoin_tested=False)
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
    with tempfile.TemporaryDirectory(prefix="chunkshift-etcd-failover-",dir=root) as tmp:
        run(binary,ctl,Path(tmp),args.output)
