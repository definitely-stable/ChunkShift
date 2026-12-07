"""Owned disposable loopback anchor server; never a production service."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import signal
import socketserver
import ssl
import subprocess
import threading
import time

from anchor_service import (SLOTS, ROLES, receive, send, request_shape, operate,
                            initialize, signed_reply, permitted)
from checkpoint_provider import wire, parse, shape
from durable_trust import domain_id
from external_anchor import record_digest
from recovery_proposal import require


def fingerprint(path):
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(path.read_text(encoding="ascii"))).hexdigest()


def identity():
    fields = dict(line.split(":",1) for line in Path("/proc/self/status").read_text().splitlines() if ":" in line)
    return dict(uid=os.getuid(),euid=os.geteuid(),gid=os.getgid(),
                cap_eff=int(fields["CapEff"].strip(),16),groups=os.getgroups())


def serve(root, config, init):
    os.umask(0o077)
    ids = identity()
    require(ids["uid"]==ids["euid"]!=0 and ids["cap_eff"]==0 and
            root.stat().st_uid==ids["uid"] and root.stat().st_mode & 0o777==0o700,
            "unsafe service identity")
    shape(config,("roles","race","drop"))
    roles = config["roles"]
    require(type(roles) is dict and set(roles.values())==set(ROLES) and len(roles)==len(ROLES) and
            all(domain_id(x) for x in roles),"invalid pinned role map")
    race, drop = config["race"],config["drop"]
    require(set(race)=={s for s in SLOTS if s.endswith("-race")} and
            set(drop)=={s for s in SLOTS if s.endswith("-lost")} and
            all(type(v) is list and len(v)==2 and all(domain_id(x) for x in v) for v in race.values()) and
            all(domain_id(x) for x in drop.values()),"invalid fault plan")
    planned=[x for v in race.values() for x in v]+list(drop.values())
    require(len(set(planned))==18,"fault challenge collision")
    private, public, db = (root/n for n in ("signing.pem","public.pem","anchor.db"))
    if init:
        require(not any(p.exists() for p in (private,public,db)),"implicit reinitialization")
        subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",str(private)],
                       check=True,capture_output=True,timeout=10)
        subprocess.run(["openssl","pkey","-in",str(private),"-pubout","-out",str(public)],
                       check=True,capture_output=True,timeout=10)
        initialize(db)
    require(all(p.is_file() and not p.is_symlink() and p.stat().st_uid==ids["uid"] and
                p.stat().st_mode & 0o077==0 for p in (private,public,db)),"unsafe retained service files")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version=ssl.TLSVersion.TLSv1_2
    context.options |= ssl.OP_NO_TICKET
    context.num_tickets=0
    context.verify_mode=ssl.CERT_REQUIRED
    context.load_verify_locations(cafile=str(root/"ca.crt"))
    context.load_cert_chain(str(root/"server.crt"),str(root/"server.key"))
    barriers={s:threading.Barrier(2,timeout=10) for s in race}
    lock=threading.Lock()
    seq=0
    def event(kind,**fields):
        nonlocal seq
        with lock:
            print(wire(dict(sequence=seq,kind=kind,monotonic_ns=time.monotonic_ns(),**fields)).decode("ascii"),
                  flush=True)
            seq+=1

    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            self.request.settimeout(15)
            try:
                channel=context.wrap_socket(self.request,server_side=True)
            except ssl.SSLError as exc:
                event("tls-reject",reason=exc.reason,client_port=self.client_address[1])
                return
            with channel:
                peer=hashlib.sha256(channel.getpeercert(binary_form=True)).hexdigest()
                role=roles.get(peer,"unknown")
                try:
                    require(not channel.session_reused and channel.version() in ("TLSv1.2","TLSv1.3"),
                            "unexpected TLS session")
                    request=request_shape(receive(channel))
                    challenge,slot,op=(request[k] for k in ("challenge","slot","op"))
                    event("request",request=request,peer=peer,role=role,
                          tls=channel.version(),client_port=self.client_address[1])
                    if init and slot in race and challenge in race[slot]:
                        require(op=="advance" and role==("writer-a" if challenge==race[slot][0] else "writer-b"),
                                "unexpected race participant")
                        barriers[slot].wait()
                    status,record,committed=operate(db,role,request)
                    event("result",challenge=challenge,status=status,
                          record=None if record is None else record.__dict__,
                          history=None if committed is None else committed.hex())
                    if init and slot in drop and challenge==drop[slot]:
                        require(op=="advance" and role=="writer-a" and status=="ok" and committed is not None,
                                "fault did not follow commit")
                        event("drop",challenge=challenge,bytes_sent=0)
                        return
                    reply=signed_reply(private,request,peer,status,record)
                    send(channel,reply)
                    event("sent",challenge=challenge,response=reply)
                except Exception as exc:
                    event("fatal",error=type(exc).__name__)
                    return

    class Server(socketserver.ThreadingTCPServer):
        daemon_threads=False
        allow_reuse_address=False

    with Server(("127.0.0.1",0),Handler) as server:
        def terminate(signum,frame):
            raise SystemExit(0)
        signal.signal(signal.SIGTERM,terminate)
        retained={}
        for path in (root,private,public,db,root/"server.key"):
            info=path.stat()
            retained[path.name]=dict(device=info.st_dev,inode=info.st_ino,uid=info.st_uid,mode=info.st_mode & 0o777)
        event("ready",pid=os.getpid(),identity=ids,port=server.server_address[1],initialize=init,
              retained=retained,
              public=public.read_text(encoding="ascii"),server_sha256=fingerprint(root/"server.crt"),
              sqlite=__import__("sqlite3").sqlite_version)
        try:
            server.serve_forever(poll_interval=.1)
        finally:
            # Join non-daemon handlers before the terminal lifecycle marker.
            server.server_close()
            event("shutdown",pid=os.getpid())


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--root",type=Path,required=True)
    p.add_argument("--config",type=Path,required=True)
    p.add_argument("--init",action="store_true")
    args=p.parse_args()
    require(os.environ.get("GITHUB_ACTIONS")=="true" and os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted",
            "hosted only")
    serve(args.root,parse(args.config.read_bytes()),args.init)
