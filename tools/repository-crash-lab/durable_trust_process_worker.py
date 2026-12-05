"""Bounded private Linux process-persistence lab, not a production backend."""
import json
import os
from pathlib import Path
import stat
import sys
from contextlib import contextmanager
from dataclasses import asdict

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"repository-preflight"))
from anchor_framing import Identity
from checkpoint_provider import parse, shape, wire, MAX_MESSAGE
from durable_trust import Provision, Stored, Witness, Cut, advance
from intent_model import Binding, InvalidIntent
from recovery_proposal import require

MAX_FILE=1536
FILE="state.json"
TEMP="state.tmp"

@contextmanager
def fd(path, flags, *, dir_fd=None, mode=0o600):
    n=os.open(path,flags,mode,dir_fd=dir_fd)
    try:
        yield n
    finally:
        os.close(n)

def directory(path):
    return fd(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)

def read_at(parent,name=FILE,missing=False):
    try:
        handle=fd(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC,dir_fd=parent)
        with handle as n:
            st=os.fstat(n)
            require(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and
                    st.st_dev==os.fstat(parent).st_dev and 0<=st.st_size<=MAX_FILE,
                    "invalid lab state object")
            raw=bytearray()
            while len(raw)<=MAX_FILE:
                chunk=os.read(n,MAX_FILE+1-len(raw))
                if not chunk:
                    break
                raw.extend(chunk)
            after=os.fstat(n)
            require(len(raw)==st.st_size==after.st_size and
                    (st.st_dev,st.st_ino,st.st_mtime_ns,st.st_ctime_ns)==
                    (after.st_dev,after.st_ino,after.st_mtime_ns,after.st_ctime_ns),
                    "unstable lab state read")
            return bytes(raw)
    except FileNotFoundError:
        if missing:
            return None
        raise

def read_state(path):
    with directory(path) as parent:
        return read_at(parent,missing=True)

def persist(path,raw,expected):
    # Private single writer and supervisor only. No claims about hostile
    # pathname races or arbitrary directories, no retry after an error.
    require(type(raw) is bytes and 0<len(raw)<=MAX_FILE,"invalid state extent")
    with directory(path) as parent:
        require(read_at(parent,missing=True)==expected,"unexpected previous state")
        with fd(TEMP,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,
                dir_fd=parent) as n:
            require(os.write(n,raw)==len(raw),"short state write")
            os.fsync(n)
        require(read_at(parent,TEMP)==raw,"temporary state differs")
        require(read_at(parent,missing=True)==expected,"previous state changed")
        os.replace(TEMP,FILE,src_dir_fd=parent,dst_dir_fd=parent)
        os.fsync(parent)
        require(read_at(parent)==raw,"installed state differs")

def encode_source(s):
    return wire(dict(generation=s.generation,history=s.history.hex()))

def decode_source(raw):
    v=parse(raw)
    shape(v,("generation","history"))
    require(type(v["history"]) is str,"invalid history encoding")
    try:
        h=bytes.fromhex(v["history"])
    except ValueError as exc:
        raise InvalidIntent("invalid history hex") from exc
    require(h.hex()==v["history"],"noncanonical history hex")
    return Stored(v["generation"],h)

def encode_witness(w):
    return wire(asdict(w))

def decode_witness(raw):
    v=parse(raw)
    shape(v,("domain","generation","commitment"))
    return Witness(**v)

def encode_provision(p):
    return dict(repository=p.identity.repository.hex(),ledger=p.identity.ledger.hex(),
                binding=asdict(p.binding),suite=p.suite,
                repository_domain=p.repository_domain,source_domain=p.source_domain,
                witness_domain=p.witness_domain,independent=p.independent,
                authenticated_current=p.authenticated_current)

def decode_provision(v):
    shape(v,("repository","ledger","binding","suite","repository_domain",
             "source_domain","witness_domain","independent","authenticated_current"))
    shape(v["binding"],("transaction","pack","digest","length"))
    return Provision(Identity(bytes.fromhex(v["repository"]),bytes.fromhex(v["ledger"])),
                     Binding(**v["binding"]),v["suite"],v["repository_domain"],
                     v["source_domain"],v["witness_domain"],v["independent"],
                     v["authenticated_current"])

def emit(v):
    raw=wire(v)+b"\n"
    require(len(raw)<=MAX_MESSAGE,"response too large")
    sys.stdout.buffer.write(raw)
    sys.stdout.buffer.flush()

def receive():
    raw=sys.stdin.buffer.readline(MAX_MESSAGE+1)
    require(0<len(raw)<=MAX_MESSAGE and raw.endswith(b"\n"),"invalid command extent")
    return parse(raw[:-1])

def writer(path,config):
    p=decode_provision(config["provision"])
    expected=decode_witness(wire(config["expected"]))
    original=read_state(path)
    old=decode_source(original)
    result=advance(p,old,expected,expected,bytes.fromhex(config["extension"]),Cut.AFTER_ACK)
    # This is the actual writer boundary, not the modeled ACK flag.
    emit(dict(stage="ready",pid=os.getpid(),role="writer"))
    require(receive()=={"op":"go"},"wrong start command")
    new=encode_source(result.source)
    persist(path,new,original)
    emit(dict(stage="local",source=new.hex()))
    require(receive()=={"op":"request-cas"},"wrong CAS command")
    emit(dict(stage="cas",expected=asdict(expected),next=asdict(result.witness)))
    reply=receive()
    require(reply==dict(advanced=True,witness=asdict(result.witness)),
            "witness did not confirm exact CAS")
    emit(dict(stage="ack",generation=result.source.generation))
    # Stay parked until the supervisor kills this owned process.
    require(receive()=={"op":"never"},"writer continued after ACK")
    raise InvalidIntent("unexpected writer continuation")

def witness(path,config):
    old=decode_witness(wire(config["old"]))
    new=decode_witness(wire(config["new"]))
    require(old.domain==new.domain and new.generation==old.generation+1,"invalid allowed CAS")
    emit(dict(stage="ready",pid=os.getpid(),role="witness"))
    while True:
        request=receive()
        current=decode_witness(read_state(path))
        require(current in (old,new),"unexpected witness state")
        if request=={"op":"stop"}:
            emit(dict(stopped=True))
            return
        if request=={"op":"read"}:
            emit(dict(witness=asdict(current)))
            continue
        shape(request,("op","expected","next"))
        require(request["op"]=="cas","invalid witness operation")
        if (request["expected"]==asdict(old) and request["next"]==asdict(new)
                and current==old):
            persist(path,encode_witness(new),encode_witness(old))
            emit(dict(advanced=True,witness=asdict(new)))
        else:
            emit(dict(advanced=False,witness=asdict(current)))

def reader(path,config):
    emit(dict(stage="ready",pid=os.getpid(),role="reader"))
    require(receive()=={"op":"read"},"invalid restart request")
    data=read_state(path)
    emit(dict(source=None if data is None else data.hex()))
    require(receive()=={"op":"stop"},"invalid reader close")
    emit(dict(stopped=True))

if __name__=="__main__":
    require(sys.platform=="linux" and os.environ.get("GITHUB_ACTIONS")=="true" and
            os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and os.getuid()!=0,
            "hosted Linux only")
    role,path,config=sys.argv[1:]
    require(role in ("writer","witness","reader"),"unknown lab role")
    {"writer":writer,"witness":witness,"reader":reader}[role](Path(path),parse(config.encode("ascii")))
