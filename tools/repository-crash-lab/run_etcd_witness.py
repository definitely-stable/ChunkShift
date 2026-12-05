"""Pinned real etcd, mTLS and CAS experiment on disposable hosted loopback."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict,replace
import hashlib
import json
import os
from pathlib import Path
import secrets
import signal
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"repository-preflight"))
from etcd_witness import Channel,Client,Snapshot,bootstrap,header,b64,verify_shutdown
from checkpoint_provider import wire
from durable_trust import admit
from durable_trust_corpus import fixture,provision,witnesses,reference_seal,outcome
from intent_model import InvalidIntent
from recovery_proposal_corpus import seeds,requested
from recovery_proposal import require

QUALIFICATION="ETCD_WITNESS_PROTOCOL_PILOT_ONLY"
RELEASE="3.6.17"


def write(path,raw):
    with path.open("xb") as f:
        f.write(raw)


def command(*args,cwd=None):
    return subprocess.run([str(x) for x in args],cwd=cwd,check=True,
                          stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30).stdout


def certs(root,evidence):
    # All keys are ephemeral, generated in the owned temporary directory,
    # never uploaded. Separate CA for trust-negative control.
    for name in ("ca","wrong-ca"):
        command("openssl","req","-x509","-newkey","rsa:2048","-nodes","-days","2",
                "-subj","/CN="+name,"-keyout",name+".key","-out",name+".crt",
                "-addext","basicConstraints=critical,CA:TRUE","-addext",
                "keyUsage=critical,keyCertSign,cRLSign",cwd=root)
    for name,ext in (("server","subjectAltName=IP:127.0.0.1\nextendedKeyUsage=serverAuth\n"),
                     ("client","extendedKeyUsage=clientAuth\n"),
                     ("gateway","subjectAltName=IP:127.0.0.1\nextendedKeyUsage=clientAuth\n")):
        command("openssl","req","-newkey","rsa:2048","-nodes","-subj","/CN="+name,
                "-keyout",name+".key","-out",name+".csr",cwd=root)
        (root/(name+".ext")).write_text(ext,encoding="ascii")
        command("openssl","x509","-req","-in",name+".csr","-CA","ca.crt","-CAkey","ca.key",
                "-CAcreateserial","-out",name+".crt","-days","2","-sha256",
                "-extfile",name+".ext",cwd=root)
    # etcd's internal gateway is itself a TLS client. Provision a separate
    # clientAuth leaf rather than broadening the serverAuth certificate.
    # Check purpose separation before starting etcd, including the original
    # failing profile as a negative control.
    for name,purpose in (("server","sslserver"),("client","sslclient"),
                         ("gateway","sslclient")):
        command("openssl","verify","-CAfile","ca.crt","-purpose",purpose,
                name+".crt",cwd=root)
    wrong=subprocess.run(["openssl","verify","-CAfile","ca.crt","-purpose",
                          "sslclient","server.crt"],cwd=root,stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE,timeout=30)
    require(wrong.returncode!=0 and b"unsuitable certificate purpose" in wrong.stderr,
            "server-only leaf unexpectedly admitted for clientAuth")
    for name in ("ca","wrong-ca","server","client","gateway"):
        write(evidence/(name+".crt"),(root/(name+".crt")).read_bytes())


def tls(root,ca="ca",client=True,leaf="client"):
    context=ssl.create_default_context(cafile=str(root/(ca+".crt")))
    context.minimum_version=ssl.TLSVersion.TLSv1_2
    if client:
        context.load_cert_chain(str(root/(leaf+".crt")),str(root/(leaf+".key")))
    return context


def ports():
    with socket.socket() as a,socket.socket() as b:
        a.bind(("127.0.0.1",0));b.bind(("127.0.0.1",0))
        return a.getsockname()[1],b.getsockname()[1]


class Server:
    def __init__(self,binary,root,evidence):
        self.binary=binary;self.root=root;self.evidence=evidence
        self.port,self.peer=ports()
        self.token=secrets.token_hex(16)
        self.process=None;self.starts=[]
        self.args=[str(binary),"--name","witness","--data-dir",str(root/"data"),
            "--listen-client-urls",f"https://127.0.0.1:{self.port}",
            "--advertise-client-urls",f"https://127.0.0.1:{self.port}",
            "--listen-peer-urls",f"http://127.0.0.1:{self.peer}",
            "--initial-advertise-peer-urls",f"http://127.0.0.1:{self.peer}",
            "--initial-cluster",f"witness=http://127.0.0.1:{self.peer}",
            "--initial-cluster-token",self.token,
            "--cert-file",str(root/"server.crt"),"--key-file",str(root/"server.key"),
            "--trusted-ca-file",str(root/"ca.crt"),"--client-cert-auth=true",
            "--client-cert-file",str(root/"gateway.crt"),
            "--client-key-file",str(root/"gateway.key")]

    def start(self):
        require(self.process is None,"server already running")
        index=len(self.starts)
        with (self.evidence/f"server-{index}.log").open("xb") as f:
            self.process=subprocess.Popen(self.args,stdout=f,stderr=subprocess.STDOUT,
                                          cwd=self.root,close_fds=True)
        self.starts.append(dict(pid=self.process.pid,argv=self.args))
        # Bounded readiness reads only before admission, no retry of CAS.
        deadline=time.monotonic()+30
        attempts=[]
        self.starts[-1]["readiness"]=attempts
        while time.monotonic()<deadline:
            require(self.process.poll() is None,"etcd startup failed")
            try:
                reply=Channel(self.port,tls(self.root),attempts).request(
                    "/v3/kv/range",dict(key=b64(b"/chunkshift-lab/readiness"),serializable=False))
                cluster,_=header(reply["header"])
                self.starts[-1]["readiness"]=attempts
                return cluster
            except InvalidIntent as exc:
                if attempts:
                    attempts[-1]["validation_error"]=str(exc)
                time.sleep(.2)
        raise InvalidIntent("etcd readiness timeout")

    def stop(self,killed):
        require(self.process is not None and self.process.poll() is None,"etcd not alive")
        if killed:
            self.process.kill()
        else:
            self.process.terminate()
        code=self.process.wait(timeout=30)
        # Persist the actual returncode before validating it, even on failure.
        self.starts[-1].update(killed=killed,exitcode=code)
        self.process=None
        if killed:
            require(code==-signal.SIGKILL,"unexpected etcd cut exit: "+str(code))
        else:
            index=len(self.starts)-1
            self.starts[-1]["shutdown"]=verify_shutdown(
                (self.evidence/f"server-{index}.log").read_bytes(),code,str(self.root/"data"))

    def cleanup(self):
        if self.process is not None:
            if self.process.poll() is None:
                self.process.kill()
                self.process.wait(timeout=30)
            self.process=None


def denied(call):
    try:
        call()
    except InvalidIntent:
        return True
    return False


def record(snapshot):
    return dict(key=snapshot.key,witness=asdict(snapshot.witness),revision=snapshot.revision,
                created=snapshot.created,version=snapshot.version)


def run(binary,root,evidence):
    certs(root,evidence)
    version=command(binary,"--version").decode("utf-8")
    require("etcd Version: "+RELEASE in version,"wrong etcd release")
    write(evidence/"version.txt",version.encode("utf-8"))
    server=Server(binary,root,evidence)
    events=[];rows=[];inputs=[];pending=[]
    prefix="/chunkshift-lab/"+server.token
    try:
        cluster=server.start()
        channel=Channel(server.port,tls(root),events)
        client=Client(channel,cluster)
        first_key=prefix+"/0/main"
        # Actual TLS negative controls, not simulated callback errors.
        require(denied(lambda: Client(Channel(server.port,tls(root,client=False),events),
                    cluster).read(first_key)) and events[-1]["status"] is None,
                "server admitted missing client certificate")
        require(denied(lambda: Client(Channel(server.port,tls(root,ca="wrong-ca"),events),
                    cluster).read(first_key)) and events[-1]["status"] is None,
                "client admitted untrusted server certificate")
        require(denied(lambda: Client(Channel(server.port,tls(root,leaf="server"),events),
                    cluster).read(first_key)) and events[-1]["status"] is None,
                "server admitted serverAuth-only client certificate")
        require(denied(lambda: Client(channel,cluster^1).read(first_key)),
                "wrong cluster pin admitted")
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
            require(client.read(key) is None,"unexpected existing witness")
            require(bootstrap(channel,cluster,key,w["old"]),"genesis CAS refused")
            require(not bootstrap(channel,cluster,key,w["old"]),"genesis overwrite accepted")
            old=client.read(key)
            require(old.witness==w["old"] and old.version==1,"wrong initial witness")
            # Deliberately discard the actual acknowledged result at the
            # application boundary. Never retry a possibly applied CAS.
            require(client.cas(old,w["new"]),"expected CAS refused")
            current=client.read(key)
            require(current.witness==w["new"] and current.version==2 and
                    current.created==old.created and current.revision>old.revision,
                    "lost-reply readback differs")
            require(not client.cas(old,fork),"stale CAS accepted")
            # Same value with stale mod revision, and current mod revision
            # with wrong expected value, independently test both predicates.
            wrong_revision=replace(old,witness=current.witness)
            next3=replace(w["new"],generation=3)
            require(not client.cas(wrong_revision,next3),"stale revision accepted")
            wrong_value=replace(current,witness=fork)
            require(not client.cas(wrong_value,next3),"wrong value accepted")
            require(client.read(key)==current,"failed CAS modified state")
            # Two actual independent concurrent connections to the same key.
            require(bootstrap(channel,cluster,race,w["old"]),"race genesis failed")
            race_old=client.read(race)
            gate=threading.Barrier(2,timeout=15)
            def contender(candidate):
                trace=[]
                own=Client(Channel(server.port,tls(root),trace),cluster)
                gate.wait()
                result=own.cas(race_old,candidate)
                return result,trace
            with ThreadPoolExecutor(max_workers=2) as pool:
                a=pool.submit(contender,w["new"]);b=pool.submit(contender,fork)
                left,right=a.result(timeout=30),b.result(timeout=30)
            require(int(left[0])+int(right[0])==1,"race did not have one winner")
            events.extend(left[1]);events.extend(right[1])
            winner=client.read(race)
            want=w["new"] if left[0] else fork
            require(winner.witness==want and winner.version==2 and
                    winner.revision>race_old.revision,"race winner differs")
            # The actual service is same-host. Never qualify its rollback
            # topology using caller-controlled booleans. A separate model
            # projection is explicitly conditional on independence.
            scope=requested(c)
            require(denied(lambda: admit(replace(p,independent=False),sources["new"],
                                         current.witness)),"unqualified backend admitted")
            for s in ("old","old-renumbered","fork","new","missing","corrupt"):
                review=outcome(p,sources[s],current.witness,images["new"],scope)
                require(review["admitted"] is (s=="new") and
                        review["validated"] is (s=="new") and review["authority"]=="NONE"
                        and review["ack_status"]=="UNKNOWN" and review["replay_denied"],
                        "conditional model projection differs")
            pending.append((c,key,race,current,winner))
            rows.append(dict(case=c.key,genesis=True,duplicate_genesis_denied=True,
                stale_cas_denied=True,stale_revision_denied=True,wrong_value_denied=True,
                lost_reply_injected=True,conditional_admission_count=1,
                conditional_refusals=5,production_admitted=False,race_winners=1,
                race_choice="new" if left[0] else "fork",main=record(current),
                race=record(winner),authority="NONE",ack_status="UNKNOWN"))
        server.stop(True)
        require(denied(lambda: client.read(first_key)),"stopped service admitted read")
        restarted=server.start()
        require(restarted==cluster,"cluster identity changed on restart")
        for row,(_,key,race,current,winner) in zip(rows,pending):
            require(client.read(key)==current and client.read(race)==winner,
                    "restarted service differs")
            row["restart_verified"]=True
        server.stop(False)
    finally:
        server.cleanup()
        write(evidence/"server-lifecycle.json",wire(server.starts)+b"\n")
        write(evidence/"gateway.json",wire(events)+b"\n")
        write(evidence/"cases.jsonl",b"".join(wire(r)+b"\n" for r in rows))
        write(evidence/"fixtures.json",wire(inputs)+b"\n")
    require(len(rows)==6 and all(r["restart_verified"] for r in rows),"incomplete cases")
    summary=dict(commit=command("git","rev-parse","HEAD").decode().strip(),
        machine=os.uname().machine,qualification=QUALIFICATION,release=RELEASE,
        seeds=6,bootstrap_success=12,duplicate_genesis_denied=6,primary_cas_success=6,
        stale_cas_denied=6,stale_revision_denied=6,wrong_value_denied=6,
        race_attempts=12,race_winners=6,restart_keys=12,
        conditional_admissions=6,conditional_refusals=30,
        tls_missing_client_denied=True,tls_wrong_ca_denied=True,tls_wrong_eku_denied=True,
        wrong_cluster_denied=True,
        unavailable_denied=True,authority="NONE",ack_status="UNKNOWN",
        independent_domain=False,qualified_backend=False,physical_durability=False,
        production_admitted=False)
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
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    root=Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    binary=args.binary.resolve(strict=True)
    require(root in binary.parents and args.output.parent.resolve()==root and
            not args.output.exists(),"unsafe lab paths")
    args.output.mkdir()
    with tempfile.TemporaryDirectory(prefix="chunkshift-etcd-",dir=root) as tmp:
        run(binary,Path(tmp),args.output)
