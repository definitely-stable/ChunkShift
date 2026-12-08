"""Same-host, separate-UID service qualification on disposable hosted Linux."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
import errno
import hashlib
import json
import os
from pathlib import Path
import pwd
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time

from run_etcd_witness import command, write, denied
from run_external_anchor import replace_file
from anchor_service import ROLES, receive, send, verify_reply
from anchor_service_server import fingerprint, identity
from checkpoint_provider import wire, parse
from durable_trust import Stored, Witness
from durable_trust_corpus import fixture, provision, witnesses, reference_seal
from external_anchor import Record, ZERO, record_digest, gates
from recovery_proposal import require
from recovery_proposal_corpus import seeds

QUALIFICATION="ANCHOR_SERVICE_UID_CAS_ONLY"


def credentials(root, evidence):
    for ca in ("ca","wrong-ca"):
        command("openssl","req","-x509","-newkey","rsa:2048","-nodes","-days","2",
                "-subj","/CN="+ca,"-keyout",ca+".key","-out",ca+".crt",
                "-addext","basicConstraints=critical,CA:TRUE",
                "-addext","keyUsage=critical,keyCertSign,cRLSign",cwd=root)
    for name in ("server",*ROLES,"wrong-client"):
        issuer="wrong-ca" if name=="wrong-client" else "ca"
        ext="extendedKeyUsage=clientAuth\n" if name!="server" else "extendedKeyUsage=serverAuth\nsubjectAltName=IP:127.0.0.1\n"
        write(root/(name+".ext"),ext.encode("ascii"))
        command("openssl","req","-newkey","rsa:2048","-nodes","-subj","/CN="+name,
                "-keyout",name+".key","-out",name+".csr",cwd=root)
        command("openssl","x509","-req","-in",name+".csr","-CA",issuer+".crt",
                "-CAkey",issuer+".key","-CAcreateserial","-out",name+".crt",
                "-days","2","-sha256","-extfile",name+".ext",cwd=root)
        command("openssl","verify","-CAfile",issuer+".crt","-purpose",
                "sslserver" if name=="server" else "sslclient",name+".crt",cwd=root)
        (root/(name+".key")).chmod(0o600)
    for name in ("ca","wrong-ca","server",*ROLES,"wrong-client"):
        write(evidence/(name+".crt"),(root/(name+".crt")).read_bytes())


def sudo(*args):
    return command("sudo","-n",*args)


def as_service(*args):
    return ["sudo","-n","-u","nobody","--",*map(str,args)]


def read_events(path):
    raw=path.read_bytes()
    require(len(raw)<=4*1024*1024,"server log extent")
    return [json.loads(line) for line in raw.splitlines()]


def probe(path, flags):
    try:
        fd=os.open(path,flags)
    except PermissionError as exc:
        require(exc.errno==errno.EACCES,"unexpected DAC error")
        return exc.errno
    os.close(fd)
    require(False,"unprivileged access succeeded")


def run(base,evidence):
    server,client,code=(base/n for n in ("server","client","code"))
    for d in (server,client,code):
        d.mkdir(mode=0o700)
    service=pwd.getpwnam("nobody")
    client_id=identity()
    require(client_id["uid"]==client_id["euid"]!=0 and client_id["cap_eff"]==0 and
            service.pw_uid not in (0,client_id["uid"]),"unsafe client identity")
    credentials(client,evidence)
    for name in ("ca.crt","server.crt","server.key"):
        shutil.copyfile(client/name,server/name)
        (server/name).chmod(0o600)
    (client/"server.key").unlink()
    roles={fingerprint(client/(r+".crt")):r for r in ROLES}
    require(len(roles)==5,"role certificate collision")
    # Copy only trusted exact-head Python source; no client-writable code
    # after supervisor switches ownership to root.
    for p in (Path(__file__).resolve().parents[1]/"repository-preflight").glob("*.py"):
        shutil.copyfile(p,code/p.name)
        (code/p.name).chmod(0o644)
    code.chmod(0o755)
    base.chmod(0o755)
    timeline, fixtures, rows, calls, challenges=[],[],[],[],set()
    call_lock=threading.Lock()
    processes=[]
    port=None
    signing_public=client/"anchor-public.pem"

    def nonce():
        value=secrets.token_hex(32)
        require(value!=ZERO and value not in challenges,"challenge collision")
        challenges.add(value)
        return value

    def event(kind,**fields):
        with call_lock:
            timeline.append(dict(sequence=len(timeline),kind=kind,**fields))

    race={f"case-{i}-race":[nonce(),nonce()] for i in range(6)}
    drop={f"case-{i}-lost":nonce() for i in range(6)}
    config=dict(roles=roles,race=race,drop=drop)
    write(code/"config.json",wire(config))
    (code/"config.json").chmod(0o644)
    write(evidence/"config.json",wire(config)+b"\n")
    # root-owned parent prevents rename of the service directory by the
    # ordinary client UID. The privileged supervisor remains trusted.
    sudo("chown","-R","root:root",str(code))
    sudo("chown",f"{service.pw_uid}:{service.pw_gid}",str(server))
    for name in ("ca.crt","server.crt","server.key"):
        sudo("chown",f"{service.pw_uid}:{service.pw_gid}",str(server/name))
    sudo("chown","root:root",str(base))

    def start(index):
        nonlocal port
        log=evidence/f"server-{index}.jsonl"
        args=as_service("env","GITHUB_ACTIONS=true","RUNNER_ENVIRONMENT=github-hosted",
                        sys.executable,"-B",code/"anchor_service_server.py",
                        "--root",server,"--config",code/"config.json")
        if index==0:
            args.append("--init")
        with log.open("xb") as out:
            proc=subprocess.Popen(args,stdout=out,stderr=subprocess.STDOUT,cwd=code)
        entry=dict(process=proc,pid=None,log=log)
        processes.append(entry)
        deadline=time.monotonic()+30
        while time.monotonic()<deadline:
            require(proc.poll() is None,"anchor startup failed")
            raw=log.read_bytes()
            if b"\n" in raw:
                ready=json.loads(raw.splitlines()[0])
                require(ready["kind"]=="ready" and ready["initialize"] is (index==0),"unexpected readiness")
                entry["pid"]=ready["pid"]
                break
            time.sleep(.05)
        else:
            require(False,"anchor readiness timeout")
        ids=ready["identity"]
        require(ids["uid"]==ids["euid"]==service.pw_uid and ids["cap_eff"]==0 and
                ready["server_sha256"]==fingerprint(client/"server.crt"),"service identity differs")
        actual=Path(f"/proc/{ready['pid']}/status").read_text()
        uidline=next(x for x in actual.splitlines() if x.startswith("Uid:"))
        capline=next(x for x in actual.splitlines() if x.startswith("CapEff:"))
        require(all(int(v)==service.pw_uid for v in uidline.split()[1:]) and
                int(capline.split()[1],16)==0,"actual service UID/capability differs")
        retained=ready["retained"]
        require(set(retained)=={"server","signing.pem","public.pem","anchor.db","server.key"} and
                all(v["uid"]==service.pw_uid and v["device"]>0 and v["inode"]>0 and
                    v["mode"]==(0o700 if k=="server" else 0o600) for k,v in retained.items()),
                "protected file inventory differs")
        entry["retained"]=retained
        if index:
            require(retained==processes[0]["retained"],"retained file identity differs")
        pem=ready["public"].encode("ascii")
        if index==0:
            write(signing_public,pem)
            write(evidence/"anchor-public.pem",pem)
        else:
            require(signing_public.read_bytes()==pem,"signing identity changed on restart")
        port=ready["port"]
        event("start",index=index,argv=args,ready=ready,proc_uid=uidline,proc_cap_eff=capline)
        return entry

    def stop(entry,index):
        proc=entry["process"]
        require(proc.poll() is None and entry["pid"] is not None,"service not alive")
        sudo("kill","-TERM",str(entry["pid"]))
        require(proc.wait(timeout=20)==0,"service shutdown differs")
        events=read_events(entry["log"])
        require(events[-1]["kind"]=="shutdown" and events[-1]["pid"]==entry["pid"] and
                not any(e["kind"]=="fatal" for e in events),"server fatal or unclean shutdown")
        event("stop",index=index,pid=entry["pid"],exitcode=proc.returncode)

    def context(role,negative=False):
        ctx=ssl.create_default_context(cafile=str(client/"ca.crt"))
        ctx.minimum_version=ssl.TLSVersion.TLSv1_2
        if negative:
            ctx.maximum_version=ssl.TLSVersion.TLSv1_2
        if role is not None:
            ctx.load_cert_chain(str(client/(role+".crt")),str(client/(role+".key")))
        return ctx

    def negative_tls(role, index):
        ctx=context(role,True)
        with socket.create_connection(("127.0.0.1",port),timeout=10) as raw:
            local_port=raw.getsockname()[1]
            try:
                with ctx.wrap_socket(raw,server_hostname="127.0.0.1"):
                    require(False,"unauthorized TLS established")
            except ssl.SSLError as exc:
                expected="SSLV3_ALERT_HANDSHAKE_FAILURE" if role is None else "TLSV1_ALERT_UNKNOWN_CA"
                require(exc.reason==expected,"unexpected TLS negative")
                event("tls-negative",index=index,role=role,client_port=local_port,reason=exc.reason)

    def rpc(role,request,expect,*,lost=False):
        peer=fingerprint(client/(role+".crt"))
        ctx=context(role)
        with socket.create_connection(("127.0.0.1",port),timeout=15) as raw:
            local_port=raw.getsockname()[1]
            with ctx.wrap_socket(raw,server_hostname="127.0.0.1") as sock:
                actual=hashlib.sha256(sock.getpeercert(binary_form=True)).hexdigest()
                require(actual==fingerprint(client/"server.crt") and not sock.session_reused and
                        sock.version() in ("TLSv1.2","TLSv1.3"),"wrong TLS service identity")
                tls=sock.version()
                send(sock,request)
                response=receive(sock,allow_empty=lost)
                if lost:
                    require(response is None,"lost response unexpectedly received")
                    result=None
                else:
                    status,result=verify_reply(signing_public,request,peer,response)
                    require(status in (expect if type(expect) is tuple else (expect,)),
                            "unexpected signed status: "+status)
        row=dict(role=role,peer=peer,server_sha256=actual,port=port,client_port=local_port,
                 tls=tls,request=request,response=response,client_status="UNKNOWN" if lost else status,
                 eof=lost)
        with call_lock:
            calls.append(row)
        event("rpc",challenge=request["challenge"],client_status=row["client_status"])
        return result,response

    def req(slot,op,record=None,expected=None,challenge=None):
        value=dict(slot=slot,op=op,challenge=nonce() if challenge is None else challenge)
        if record is not None:
            value["record"]=asdict(record)
        if expected is not None:
            value["expected"]=expected
        return value

    def isolate():
        for name in ("signing.pem","anchor.db","server.key"):
            for flag in (os.O_RDONLY,os.O_WRONLY):
                result=probe(server/name,flag)
                event("dac-negative",actor="client",path=name,flags=flag,errno=result)
        require(base.stat().st_uid==0 and base.stat().st_mode & 0o777==0o755,
                "service parent is client-writable")
        target=base/"rename-probe"
        try:
            os.rename(server,target)
        except PermissionError as exc:
            require(exc.errno==errno.EACCES,"unexpected rename denial")
            event("dac-negative",actor="client",path="server-directory",operation="rename",errno=exc.errno)
        else:
            os.rename(target,server)
            require(False,"unprivileged service directory rename succeeded")
        # Service UID cannot read client key, even though it has its own TLS
        # and signing keys. No sudo inside the unprivileged probe.
        script=("import os,sys,errno,json; from pathlib import Path; "
                "p=Path(sys.argv[1]); "
                "assert os.geteuid()==int(sys.argv[2]) and os.geteuid()!=0; "
                "\ntry: fd=os.open(p,os.O_RDONLY)\nexcept PermissionError as e: "
                "\n assert e.errno==errno.EACCES\n print(json.dumps({'uid':os.geteuid(),'errno':e.errno}))"
                "\nelse:\n os.close(fd); raise SystemExit(3)")
        out=command(*as_service(sys.executable,"-B","-c",script,client/"writer-a.key",service.pw_uid))
        result=json.loads(out)
        require(result==dict(uid=service.pw_uid,errno=errno.EACCES),"reverse DAC differs")
        event("dac-negative",actor="service",path="writer-a.key",flags=os.O_RDONLY,**result)

    def local_observation(slot,label,p,sources,w,record,chosen,fence,proof):
        directory=client/slot
        directory.mkdir(exist_ok=True)
        for name in ("repository","source"):
            replace_file(directory/name,wire(dict(generation=sources[chosen].generation,
                                              history=sources[chosen].history.hex())))
        replace_file(directory/"witness",wire(asdict(w[chosen])))
        def stored(name):
            value=parse((directory/name).read_bytes())
            return Stored(value["generation"],bytes.fromhex(value["history"]))
        values=(stored("repository"),stored("source"),Witness(**parse((directory/"witness").read_bytes())))
        actual=gates(p,*values,record.cluster,fence,record)
        expected=dict(context=True,cluster=True,fence=fence==record.fence,
                      repository=chosen!="old",source=chosen!="old",witness=chosen!="old")
        require(actual==expected and all(actual.values())==(label=="current"),"rollback oracle differs")
        rows.append(dict(slot=slot,label=label,state=chosen,fence=fence,proof=proof,
                         gates=actual,conditional_match=all(actual.values()),
                         local_bytes={n:(directory/n).read_bytes().hex() for n in ("repository","source","witness")},
                         authority="NONE",ack_status="UNKNOWN",production_admitted=False))

    final={}
    try:
        first=start(0)
        isolate()
        negative_tls(None,0)
        negative_tls("wrong-client",0)
        for i,c in enumerate(seeds()):
            cp,h,images,sources=fixture(c)
            p=provision(cp,"independent")
            w=witnesses(p,h)
            w["fork"]=reference_seal(p,2,h["fork"][0])
            for mode in ("race","lost"):
                slot=f"case-{i}-{mode}"
                cluster=nonce()
                old=Record(cp.identity.repository.hex(),cp.identity.ledger.hex(),p.witness_domain,
                           cluster,1,1,w["old"].commitment,ZERO)
                new=replace(old,generation=2,fence=2,commitment=w["new"].commitment,previous=record_digest(old))
                fork=replace(new,commitment=w["fork"].commitment)
                fixtures.append(dict(slot=slot,case=c.key,repository=old.repository,ledger=old.ledger,
                    binding=asdict(cp.binding),suite=cp.suite,domains=[p.repository_domain,p.source_domain,p.witness_domain],
                    histories={n:v[0].hex() for n,v in h.items()},seals={n:asdict(w[n]) for n in ("old","new","fork")},
                    old=asdict(old),new=asdict(new),fork=asdict(fork)))
                rpc("reader",req(slot,"read"),"missing")
                rpc("foreign",req(slot,"read"),"denied")
                rpc("reader",req(slot,"genesis",old),"denied")
                require(rpc("owner",req(slot,"genesis",old),"ok")[0]==old,"genesis differs")
                rpc("owner",req(slot,"genesis",old),"conflict")
                rpc("owner",req(slot,"advance",new,record_digest(old)),"denied")
                rpc("reader",req(slot,"advance",new,record_digest(old)),"denied")
                rpc("writer-a",req(slot,"advance",replace(new,cluster=nonce()),record_digest(old)),"invalid")
                require(rpc("reader",req(slot,"read"),"ok")[0]==old,"old read differs")
                if mode=="race":
                    a=req(slot,"advance",new,record_digest(old),race[slot][0])
                    b=req(slot,"advance",fork,record_digest(old),race[slot][1])
                    # Same transport and signature validation as sequential calls.
                    def contender(role,request):
                        record,proof=rpc(role,request,("ok","conflict"))
                        return proof["body"]["status"],record
                    with ThreadPoolExecutor(max_workers=2) as pool:
                        fa=pool.submit(contender,"writer-a",a)
                        fb=pool.submit(contender,"writer-b",b)
                        results=[fa.result(),fb.result()]
                    require(sorted(v[0] for v in results)==["conflict","ok"],"not one race winner")
                    winner=next(v[1] for v in results if v[0]=="ok")
                    require(winner in (new,fork),"foreign race winner")
                else:
                    rpc("writer-a",req(slot,"advance",new,record_digest(old),drop[slot]),"ok",lost=True)
                    winner=new
                chosen="new" if winner==new else "fork"
                read=req(slot,"read")
                observed,proof=rpc("reader",read,"ok")
                require(observed==winner,"independent observer differs")
                local_observation(slot,"old-rollback",p,sources,w,winner,"old",2,proof)
                stale=fork if winner==new else new
                rpc("writer-b",req(slot,"advance",stale,record_digest(old)),"conflict")
                for label,fence in (("current",2),("stale-fence",1)):
                    read=req(slot,"read")
                    actual,proof=rpc("reader",read,"ok")
                    require(actual==winner,"post-conflict read differs")
                    local_observation(slot,label,p,sources,w,winner,chosen,fence,proof)
                other=dict(read,challenge=nonce())
                require(denied(lambda:verify_reply(signing_public,other,fingerprint(client/"reader.crt"),proof)) and
                        denied(lambda:verify_reply(signing_public,read,fingerprint(client/"writer-a.crt"),proof)),
                        "response replay or wrong peer accepted")
                event("proof-negatives",slot=slot,request=read,alternate=other,proof=proof)
                final[slot]=winner
        stop(first,0)
        second=start(1)
        require(first["pid"]!=second["pid"],"service PID reused")
        negative_tls(None,1)
        negative_tls("wrong-client",1)
        for slot,winner in final.items():
            require(rpc("reader",req(slot,"read"),"ok")[0]==winner,"retained restart differs")
        stop(second,1)
        logs=[read_events(x["log"]) for x in processes]
        events=[e for group in logs for e in group]
        server_requests=[e for e in events if e["kind"]=="request"]
        results=[e for e in events if e["kind"]=="result"]
        sent=[e for e in events if e["kind"]=="sent"]
        dropped=[e for e in events if e["kind"]=="drop"]
        require(len(calls)==len(server_requests)==len(results)==186 and len(sent)==180 and len(dropped)==6 and
                len({c["request"]["challenge"] for c in calls})==186 and len(rows)==36 and
                len(fixtures)==12 and len(final)==12 and sum(e["history"] is not None for e in results)==24,
                "service matrix inventory differs")
        statuses={s:sum(e["status"]==s for e in results) for s in ("ok","conflict","denied","missing","invalid")}
        require(statuses==dict(ok=84,conflict=30,denied=48,missing=12,invalid=12),"status inventory")
        for slot,pair in race.items():
            first_result=min(e["sequence"] for e in logs[0] if e["kind"]=="result" and e["challenge"] in pair)
            require(sum(e["kind"]=="request" and e["request"]["challenge"] in pair and
                        e["sequence"]<first_result for e in logs[0])==2,"race did not overlap at server")
        require(sum(e["kind"]=="tls-reject" for e in events)==4 and
                sum(e["kind"]=="dac-negative" for e in timeline)==8 and
                sum(r["conditional_match"] for r in rows)==12,"negative inventory")
        expected_tls={"PEER_DID_NOT_RETURN_A_CERTIFICATE","CERTIFICATE_VERIFY_FAILED"}
        for group in logs:
            negatives=[e for e in group if e["kind"]=="tls-reject"]
            require(len(negatives)==2 and {e["reason"] for e in negatives}==expected_tls,
                    "server TLS refusal differs")
            require([e["sequence"] for e in group]==list(range(len(group))),"server sequence differs")
        for slot,challenge in drop.items():
            relevant=[e for e in logs[0] if e.get("challenge")==challenge or
                      (e["kind"]=="request" and e["request"]["challenge"]==challenge)]
            require([e["kind"] for e in relevant]==["request","result","drop"] and
                    relevant[1]["status"]=="ok" and relevant[1]["history"] is not None and
                    relevant[2]["bytes_sent"]==0,"lost response not after commit")
        for group in logs:
            require(all(e["kind"] in ("ready","request","result","sent","drop","tls-reject","shutdown")
                        for e in group),"unexpected server event")
        # Match every raw client reply to its exact authenticated server event.
        by_challenge={e["request"]["challenge"]:e for e in server_requests}
        by_sent={e["challenge"]:e["response"] for e in sent}
        by_drop={e["challenge"] for e in dropped}
        for c in calls:
            ch=c["request"]["challenge"]
            s=by_challenge[ch]
            require(s["request"]==c["request"] and s["peer"]==c["peer"] and s["role"]==c["role"] and
                    s["client_port"]==c["client_port"] and s["tls"]==c["tls"] and
                    ((ch in by_drop and c["response"] is None) if c["eof"] else
                     (by_sent[ch]==c["response"])), "client/server evidence differs")
    finally:
        for entry in processes:
            proc=entry["process"]
            if proc.poll() is None:
                sudo("kill","-TERM",str(entry["pid"] or proc.pid))
                proc.wait(timeout=20)
        for name,value in (("fixtures.json",fixtures),("timeline.jsonl",timeline),
                           ("calls.jsonl",calls),("cases.jsonl",rows)):
            raw=wire(value)+b"\n" if name.endswith(".json") else b"".join(wire(x)+b"\n" for x in value)
            write(evidence/name,raw)
        # Destroy only owned disposable service files under the trusted
        # supervisor. Do not transfer service private keys to the client UID.
        sudo("rm","-rf","--",str(server),str(code))
        sudo("chown",f"{os.getuid()}:{os.getgid()}",str(base))
    summary=dict(commit=command("git","rev-parse","HEAD").decode().strip(),machine=os.uname().machine,
        qualification=QUALIFICATION,slots=12,races=6,lost_responses=6,rpc=186,signed_responses=180,
        statuses=statuses,commits=24,rollback_observations=36,rollback_denials=24,conditional_matches=12,
        restart_reads=12,tls_negatives=4,dac_negatives=8,proof_denials=24,
        client_uid=client_id["uid"],server_uid=service.pw_uid,physical_independence=False,
        separate_admin=False,interhost=False,qualified_backend=False,production_admitted=False,
        authority="NONE",ack_status="UNKNOWN")
    write(evidence/"summary.json",wire(summary)+b"\n")
    write(evidence/"sha256.txt","".join(hashlib.sha256(p.read_bytes()).hexdigest()+"  "+p.name+"\n"
                                       for p in sorted(evidence.iterdir())).encode("ascii"))
    print(json.dumps(summary,sort_keys=True))


if __name__=="__main__":
    require(sys.platform=="linux" and os.getuid()!=0 and os.environ.get("GITHUB_ACTIONS")=="true" and
            os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted","hosted Linux only")
    p=argparse.ArgumentParser()
    p.add_argument("--output",type=Path,required=True)
    args=p.parse_args()
    require(args.output.parent.resolve()==Path(os.environ["RUNNER_TEMP"]).resolve() and
            not args.output.exists(),"unsafe evidence output")
    args.output.mkdir()
    with tempfile.TemporaryDirectory(prefix="chunkshift-anchor-service-",dir="/tmp") as tmp:
        run(Path(tmp),args.output)
