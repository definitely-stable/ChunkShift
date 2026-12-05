"""Actual process cuts and independent live witness CAS; owned hosted fixtures."""
import argparse
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import re
import select
import signal
import subprocess
import sys
import tempfile
import time

from durable_trust_process_worker import (FILE,TEMP,MAX_MESSAGE,wire,parse,require,
    encode_source,decode_source,encode_witness,decode_witness,encode_provision,
    persist,read_state,directory)
from durable_trust import Stored
from durable_trust_corpus import fixture,provision,witnesses,outcome
from intent_model import InvalidIntent
from recovery_proposal_corpus import seeds,requested

HERE=Path(__file__).resolve().parent
WORKER=HERE/"durable_trust_process_worker.py"
QUALIFICATION="DURABLE_TRUST_PROCESS_CUTS_ONLY"
TIMEOUT=30
# Cut, final source, final witness, expected admission, observed image.
CASES={
    "before-local":("before-local","old","old",True,"old"),
    "after-local":("after-local","new","old",False,"new"),
    "after-witness":("after-witness","new","new",True,"new"),
    "after-ack":("after-ack","new","new",True,"new"),
    "source-old":("after-ack","old","new",False,"old"),
    "source-renumbered":("after-ack","old-renumbered","new",False,"old"),
    "source-fork":("after-ack","fork","new",False,"fork"),
    "source-missing":("after-ack","missing","new",False,"new"),
    "source-corrupt":("after-ack","corrupt","new",False,"new"),
    "witness-unavailable":("after-ack","new","unavailable",False,"new"),
    "joint-rollback":("after-ack","old","old",True,"old"),
    "cas-conflict":("after-ack","new","new",True,"new"),
}

def sha(raw):
    return hashlib.sha256(raw).hexdigest()

def write(path,raw):
    with path.open("xb") as stream:
        stream.write(raw)

def archive(path,raw):
    if raw is not None:
        write(path,raw)
    return None if raw is None else dict(bytes=len(raw),sha256=sha(raw))

class Child:
    def __init__(self,role,path,config,evidence,label,events):
        self.events=events
        self.label=label
        self.trace=evidence/(label+".trace")
        self.err=evidence/(label+".stderr")
        self.buffer=b""
        self.process=None
        self.pid=None
        self.done=False
        with self.err.open("xb") as err:
            self.process=subprocess.Popen(
                ["strace","-f","-ttt","-yy","-s","4096","-o",str(self.trace),
                 "-e","trace=execve,openat,read,write,close,fsync,renameat,renameat2,exit_group",
                 sys.executable,"-B",str(WORKER),role,str(path),wire(config).decode("ascii")],
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=err,
                bufsize=0,start_new_session=True,close_fds=True)
        try:
            row=self.receive()
            require(set(row)=={"stage","pid","role"} and row["stage"]=="ready" and
                    row["role"]==role and type(row["pid"]) is int and row["pid"]>1 and
                    row["pid"]!=os.getpid() and row["pid"]!=self.process.pid and
                    os.getpgid(row["pid"])==self.process.pid,"wrong owned child identity")
            self.pid=row["pid"]
        except BaseException:
            self.cleanup()
            raise

    def send(self,value):
        raw=wire(value)+b"\n"
        require(len(raw)<=MAX_MESSAGE and self.process.stdin.write(raw)==len(raw),
                "short child command")
        self.events.append(dict(child=self.label,direction="send",raw=raw.decode("ascii")))

    def receive(self):
        deadline=time.monotonic()+TIMEOUT
        while b"\n" not in self.buffer:
            remaining=deadline-time.monotonic()
            require(remaining>0 and select.select([self.process.stdout],[],[],remaining)[0],
                    "child reply timeout")
            data=os.read(self.process.stdout.fileno(),MAX_MESSAGE+1-len(self.buffer))
            require(bool(data),"child EOF")
            self.buffer+=data
            require(len(self.buffer)<=MAX_MESSAGE,"child reply too large")
        line,self.buffer=self.buffer.split(b"\n",1)
        raw=line+b"\n"
        value=parse(line)
        self.events.append(dict(child=self.label,direction="receive",raw=raw.decode("ascii")))
        return value

    def finish(self,killed):
        code=self.process.wait(timeout=TIMEOUT)
        require(code in (-signal.SIGKILL,128+signal.SIGKILL) if killed else code==0,
                "unexpected traced child status")
        require(self.buffer==b"" and self.process.stdout.read()==b"" and
                self.err.read_bytes()==b"","unexpected trailing child output")
        trace=self.trace.read_text(encoding="utf-8")
        require(("killed by SIGKILL" in trace) is killed,"actual process-cut trace differs")
        self.events.append(dict(child=self.label,exitcode=code,killed=killed,pid=self.pid))
        self.done=True
        self.process.stdin.close()
        self.process.stdout.close()

    def kill(self):
        require(not self.done and self.pid is not None and
                os.getpgid(self.pid)==self.process.pid,"lost owned writer")
        pidfd=os.pidfd_open(self.pid)
        try:
            signal.pidfd_send_signal(pidfd,signal.SIGKILL)
        finally:
            os.close(pidfd)
        self.finish(True)

    def stop(self):
        self.send({"op":"stop"})
        require(self.receive()=={"stopped":True},"stop not acknowledged")
        self.finish(False)

    def cleanup(self):
        if self.process is not None and not self.done:
            if self.process.poll() is None:
                try:
                    os.killpg(self.process.pid,signal.SIGKILL)
                except ProcessLookupError:
                    pass
                self.process.wait(timeout=TIMEOUT)
            self.process.stdin.close()
            self.process.stdout.close()
            self.done=True

def trace_barriers(trace,path,written):
    # Independent ordered syscall witness for the two real sync barriers.
    # This is not a general strace parser or hardware-durability proof.
    lines=trace.read_text(encoding="utf-8").splitlines()
    temp=str(path/TEMP)
    dest=str(path/FILE)
    f=[i for i,l in enumerate(lines) if "fsync(" in l and f"<{temp}>" in l and re.search(r"= 0$",l)]
    r=[i for i,l in enumerate(lines) if re.search(r"renameat2?\(",l) and
       f"<{path}>" in l and '"state.tmp"' in l and '"state.json"' in l and re.search(r"= 0$",l)]
    d=[i for i,l in enumerate(lines) if "fsync(" in l and f"<{path}>" in l and re.search(r"= 0$",l)]
    w=[i for i,l in enumerate(lines) if "write(" in l and f"<{temp}>" in l and re.search(r"= [1-9][0-9]*$",l)]
    require(len(f)==len(r)==len(d)==len(w)==int(written),"barrier inventory differs")
    if written:
        require(w[0]<f[0]<r[0]<d[0],"barrier order differs")
    return dict(writes=len(w),file_syncs=len(f),installs=len(r),directory_syncs=len(d))

def execute(c,name,root,evidence):
    cut,source_name,witness_name,admitted,repo_name=CASES[name]
    cp,h,images,sources=fixture(c)
    p=provision(cp,"independent")
    w=witnesses(p,h)
    old,new=sources["old"],sources["new"]
    scope=requested(c)
    # Pre-provision both known histories and seals outside the observed
    # Repository. Witness only gets its own state directory and allowed CAS.
    case_dir=root/name
    case_dir.mkdir()
    src=case_dir/"source"; wit=case_dir/"witness"
    src.mkdir();wit.mkdir()
    events=[];children=[]
    initial=encode_source(old);initial_witness=encode_witness(w["old"])
    persist(src,initial,None);persist(wit,initial_witness,None)
    files={}
    for label,raw in (("initial-source",initial),("initial-witness",initial_witness)):
        files[label]=archive(evidence/(label+".bin"),raw)
    config=dict(old=asdict(w["old"]),new=asdict(w["new"]))
    def spawn(role,path,conf,label):
        child=Child(role,path,conf,evidence,label,events)
        children.append(child)
        return child
    def read_witness(child):
        child.send({"op":"read"})
        reply=child.receive()
        require(set(reply)=={"witness"},"invalid live witness reply")
        return decode_witness(wire(reply["witness"]))
    try:
        host=spawn("witness",wit,config,"witness")
        current=read_witness(host)
        require(current==w["old"],"wrong initial witness")
        writer=spawn("writer",src,dict(provision=encode_provision(p),
                     expected=asdict(current),extension=new.history.hex()),"writer")
        ack=False
        cas=False
        if cut!="before-local":
            writer.send({"op":"go"})
            require(writer.receive()==dict(stage="local",source=encode_source(new).hex()),
                    "wrong local persistence receipt")
            if cut!="after-local":
                writer.send({"op":"request-cas"})
                request=writer.receive()
                require(request==dict(stage="cas",expected=asdict(w["old"]),next=asdict(w["new"])),
                        "wrong writer CAS")
                host.send(dict(op="cas",expected=request["expected"],next=request["next"]))
                reply=host.receive()
                require(reply==dict(advanced=True,witness=asdict(w["new"])),"witness CAS failed")
                cas=True
                if cut=="after-ack":
                    writer.send(reply)
                    require(writer.receive()==dict(stage="ack",generation=2),"wrong returned ACK")
                    ack=True
        writer.kill()
        actual_src,actual_wit=read_state(src),read_state(wit)
        require(actual_src==encode_source(old if cut=="before-local" else new) and
                actual_wit==encode_witness(w["new" if cas else "old"]),"post-cut bytes differ")
        files["cut-source"]=archive(evidence/"cut-source.bin",actual_src)
        files["cut-witness"]=archive(evidence/"cut-witness.bin",actual_wit)
        require(read_witness(host)==w["new" if cas else "old"],"live witness differs")
        if name=="cas-conflict":
            host.send(dict(op="cas",expected=asdict(w["old"]),next=asdict(w["new"])))
            require(host.receive()==dict(advanced=False,witness=asdict(w["new"])),
                    "stale CAS accepted")
        host.stop()
        # Explicit supervisor fault injection, after killed writer and stopped
        # witness. Never presented as an actual disk rollback or recovery.
        if source_name in ("old","old-renumbered","fork") and name not in ("before-local",):
            persist(src,encode_source(sources[source_name]),actual_src)
        elif source_name=="missing":
            with directory(src) as parent:
                os.unlink(FILE,dir_fd=parent)
                os.fsync(parent)
        elif source_name=="corrupt":
            persist(src,b"corrupt",actual_src)
        if name=="joint-rollback":
            persist(wit,initial_witness,actual_wit)
        restart=spawn("reader",src,{},"reader")
        restart.send({"op":"read"})
        reply=restart.receive()
        require(set(reply)=={"source"},"wrong restart receipt")
        raw=None if reply["source"] is None else bytes.fromhex(reply["source"])
        require(raw==read_state(src),"restart read differs from actual bytes")
        restart.stop()
        final_witness=None
        if witness_name!="unavailable":
            host2=spawn("witness",wit,config,"witness-restart")
            final_witness=read_witness(host2)
            require(final_witness==w[witness_name],"reopened witness differs")
            host2.stop()
        else:
            events.append(dict(child="witness-restart",unavailable=True,reason="stopped-no-replacement"))
        files["restart-source"]=archive(evidence/"restart-source.bin",raw)
        final_wit_raw=read_state(wit)
        files["restart-witness"]=archive(evidence/"restart-witness.bin",final_wit_raw)
        want_raw=(None if source_name=="missing" else b"corrupt" if source_name=="corrupt"
                  else encode_source(sources[source_name]))
        require(raw==want_raw and final_wit_raw==encode_witness(
                    w["new" if witness_name=="unavailable" else witness_name]),"final images differ")
        try:
            stored=decode_source(raw)
        except InvalidIntent:
            stored=None
        result=outcome(p,stored,final_witness,images[repo_name],scope)
        require(result==dict(admitted=admitted,issued=admitted,validated=admitted,
                    replay_denied=True,authority="NONE",ack_status="UNKNOWN"),"admission differs")
        # A valid source/witness is not sufficient for a different observed
        # Repository history. Check a mismatching image on every row.
        other="old" if repo_name!="old" else "new"
        mismatch=outcome(p,stored,final_witness,images[other],scope)
        require(mismatch["admitted"] is admitted and not mismatch["issued"] and
                not mismatch["validated"] and mismatch["replay_denied"],"mismatch admitted review")
        barriers=dict(writer=trace_barriers(evidence/"writer.trace",src,cut!="before-local"),
                      witness=trace_barriers(evidence/"witness.trace",wit,cas),
                      reader=trace_barriers(evidence/"reader.trace",src,False))
        if witness_name!="unavailable":
            barriers["witness-restart"]=trace_barriers(evidence/"witness-restart.trace",wit,False)
        require(not (src/TEMP).exists() and not (wit/TEMP).exists(),"residual temp")
        write(evidence/"events.json",wire(events)+b"\n")
        return dict(case=c.key,scenario=name,cut=cut,source=source_name,witness=witness_name,
                    repository=repo_name,writer_ack_observed=ack,witness_cas=cas,
                    source_reopened=True,witness_reopened=witness_name!="unavailable",
                    mismatch_validated=False,joint_rollback_outside_assumption=name=="joint-rollback",
                    files=files,barriers=barriers,**result)
    finally:
        for child in reversed(children):
            child.cleanup()

def main(output):
    require(sys.platform=="linux" and os.environ.get("GITHUB_ACTIONS")=="true" and
            os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and os.getuid()!=0,"hosted only")
    root=Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    require(output.parent.resolve()==root and not output.exists(),"unsafe evidence output")
    output.mkdir()
    rows=[]
    with tempfile.TemporaryDirectory(prefix="chunkshift-durable-trust-",dir=root) as tmp:
        work=Path(tmp)
        for i,c in enumerate(seeds()):
            seed=work/str(i);seed.mkdir()
            for name in CASES:
                evidence=output/(str(i)+"-"+name);evidence.mkdir()
                rows.append(execute(c,name,seed,evidence))
    require(len(rows)==72 and sum(r["admitted"] for r in rows)==30 and
            sum(r["validated"] for r in rows)==30 and
            sum(r["writer_ack_observed"] for r in rows)==54 and
            sum(r["witness_cas"] for r in rows)==60 and
            sum(r["witness_reopened"] for r in rows)==66 and
            sum(r["replay_denied"] for r in rows)==72,"matrix count differs")
    write(output/"cases.jsonl",b"".join(wire(r)+b"\n" for r in rows))
    summary=dict(qualification=QUALIFICATION,commit=subprocess.check_output(
        ["git","rev-parse","HEAD"],text=True).strip(),machine=os.uname().machine,
        cases=72,admitted=30,validated=30,writer_ack_observed=54,witness_cas=60,
        writer_process_cuts=72,source_reopens=72,witness_reopens=66,replay_denied=72,
        joint_rollback_controls=6,authority="NONE",ack_status="UNKNOWN",
        physical_durability=False,qualified_backend=False,joint_rollback_protected=False,
        filesystem=subprocess.check_output(["stat","-f","-c","%T",str(root)],text=True).strip())
    write(output/"summary.json",wire(summary)+b"\n")
    files=sorted(p for p in output.rglob("*") if p.is_file())
    write(output/"sha256.txt","".join(sha(p.read_bytes())+"  "+p.relative_to(output).as_posix()+"\n"
                                    for p in files).encode("ascii"))
    print(json.dumps(summary,sort_keys=True))

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--output",type=Path,required=True)
    main(parser.parse_args().output)
