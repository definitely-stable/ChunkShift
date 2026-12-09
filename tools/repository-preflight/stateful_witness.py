"""Disposable single-witness checkpoint admission lab; no production authority."""
from dataclasses import dataclass
from hashlib import sha256
import base64
import json
from pathlib import Path
import re
import sqlite3
import tempfile

from transparency_verifier import (Checkpoint, InvalidProof, as_wire, hex_digest,
                                   verify, wire)
from external_anchor import signature
from quorum_witness import public_key_snapshot
from intent_model import InvalidIntent

LOG = b"ChunkShift.StatefulLogLab.v1\0"
WITNESS = b"ChunkShift.StatefulWitnessLab.v1\0"
POLICY = b"ChunkShift.StatefulPolicyLab.v1\0"
LIMIT = 4096


def need(ok, message):
    if not ok:
        raise ValueError(message)


def shape(obj, fields):
    need(type(obj) is dict and set(obj) == set(fields), "invalid shape")


def parse(raw):
    need(type(raw) is bytes and 0 < len(raw) <= LIMIT, "invalid extent")
    try:
        obj = json.loads(raw.decode("ascii"))
        canonical = wire(obj)
    except (ValueError,TypeError,RecursionError) as exc:
        raise ValueError("invalid wire") from exc
    need(canonical == raw, "noncanonical wire")
    return obj


def cp(obj):
    shape(obj, ("scope","size","root"))
    return Checkpoint(obj["scope"],obj["size"],hex_digest(obj["root"]))


def sigbytes(text):
    need(type(text) is str and re.fullmatch(r"[0-9a-f]{128}",text) is not None,
         "invalid signature")
    return bytes.fromhex(text)


@dataclass(frozen=True)
class Policy:
    scope: str
    log: str
    witness: str

    def __post_init__(self):
        need(all(hex_digest(x) != bytes(32) for x in
                 (self.scope,self.log,self.witness)) and self.log != self.witness,
             "invalid policy")

    @property
    def digest(self):
        return sha256(POLICY+wire(self.__dict__)).hexdigest()


def pinned_verify(public, pin, domain, body, text):
    # Same canonical DER snapshot for pinning and actual verification.
    der = public_key_snapshot(public)
    need(sha256(der).hexdigest()==pin,"key pin differs")
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp)/"public.pem"
        path.write_bytes(b"-----BEGIN PUBLIC KEY-----\n"+base64.b64encode(der)+
                         b"\n-----END PUBLIC KEY-----\n")
        signature(path,domain+wire(body),sigbytes(text))


def sign_log(private, policy, checkpoint):
    body = dict(policy=policy.digest,checkpoint=as_wire(checkpoint))
    return dict(body=body,signature=signature(private,LOG+wire(body)).hex())


def authenticate(policy, public, envelope):
    shape(envelope,("body","signature"))
    body = envelope["body"]
    shape(body,("policy","checkpoint"))
    checkpoint = cp(body["checkpoint"])
    need(body["policy"]==policy.digest and checkpoint.scope==policy.scope,
         "foreign log context")
    pinned_verify(public,policy.log,LOG,body,envelope["signature"])
    return checkpoint


def decode_request(raw):
    obj = parse(raw)
    need(type(obj) is dict and obj.get("op") in ("read","admit"),"invalid operation")
    fields = ("op","challenge")
    shape(obj,fields if obj["op"]=="read" else fields+("expected","revision","candidate","proof"))
    need(hex_digest(obj["challenge"])!=bytes(32),"invalid challenge")
    if obj["op"]=="admit":
        cp(obj["expected"])
        need(type(obj["revision"]) is int and 0 <= obj["revision"] <= 127,
             "invalid revision")
        nodes = obj["proof"]
        need(type(nodes) is list and len(nodes)<=8,"invalid proof extent")
        tuple(hex_digest(x) for x in nodes)
    return obj


def connect(path):
    db = sqlite3.connect(path.resolve().as_uri()+"?mode=rw",uri=True,
                         timeout=5,isolation_level=None)
    try:
        db.execute("PRAGMA synchronous=FULL")
        need(db.execute("PRAGMA synchronous").fetchone()==(2,) and
             db.execute("PRAGMA journal_mode").fetchone()==("delete",),"unsafe SQLite profile")
        return db
    except BaseException:
        db.close()
        raise


def initialize(path, policy, public, envelope):
    initial = authenticate(policy,public,envelope)
    need(initial.size==1,"explicit size-one genesis required")
    # Exclusive creation; no implicit enrollment on a read/admit.
    with path.open("xb"):
        pass
    db = connect(path)
    try:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE state (id INTEGER PRIMARY KEY CHECK(id=1), policy TEXT NOT NULL, revision INTEGER NOT NULL, envelope BLOB NOT NULL)")
        db.execute("INSERT INTO state VALUES(1,?,?,?)",(policy.digest,0,wire(envelope)))
        db.execute("COMMIT")
    finally:
        db.close()


def load(db, policy, public):
    row = db.execute("SELECT policy,revision,envelope FROM state WHERE id=1").fetchone()
    need(row is not None and row[0]==policy.digest,"missing or foreign retained policy")
    revision,raw = row[1:]
    need(type(revision) is int and 0<=revision<=127,"invalid retained revision")
    envelope = parse(raw)
    checkpoint = authenticate(policy,public,envelope)
    need(revision<checkpoint.size,"invalid retained revision/size")
    return checkpoint,revision,envelope,raw


def snapshot(path, policy, public):
    db = connect(path)
    try:
        db.execute("BEGIN")
        checkpoint,revision,envelope,_ = load(db,policy,public)
        db.execute("COMMIT")
        return dict(checkpoint=as_wire(checkpoint),revision=revision,envelope=envelope)
    finally:
        db.close()


def receipt_body(policy,raw,status,checkpoint,revision):
    return dict(policy=policy.digest,request_sha256=sha256(raw).hexdigest(),
                challenge=decode_request(raw)["challenge"],status=status,
                checkpoint=as_wire(checkpoint),revision=revision)


def check_receipt(policy,public,raw,response,state,status):
    shape(response,("body","signature"))
    expected=receipt_body(policy,raw,status,cp(state["checkpoint"]),state["revision"])
    need(wire(response["body"])==wire(expected),"receipt binding differs")
    pinned_verify(public,policy.witness,WITNESS,expected,response["signature"])


def operate(path, policy, log_public, witness_private, witness_public, raw,
            hook=lambda phase: None):
    req = decode_request(raw)
    candidate = None
    if req["op"]=="admit":
        try:
            candidate=authenticate(policy,log_public,req["candidate"])
        except (ValueError,InvalidIntent):
            return dict(status="auth-denied")
    db=connect(path)
    try:
        db.execute("BEGIN" if candidate is None else "BEGIN IMMEDIATE")
        old,revision,_,stored=load(db,policy,log_public)
        status="read"
        if candidate is not None:
            if cp(req["expected"])!=old or req["revision"]!=revision:
                return dict(status="conflict")
            try:
                verify(old,candidate,tuple(hex_digest(x) for x in req["proof"]))
            except InvalidProof:
                return dict(status="invalid")
            if candidate==old:
                status="unchanged"
            else:
                changed=db.execute("UPDATE state SET revision=?,envelope=? WHERE id=1 AND policy=? AND revision=? AND envelope=?",
                    (revision+1,wire(req["candidate"]),policy.digest,revision,stored))
                need(changed.rowcount==1,"CAS update differs")
                old,revision,status=candidate,revision+1,"admitted"
                hook("before-commit")
        db.execute("COMMIT")
        if status=="admitted":
            hook("after-commit")
    finally:
        db.close()
    # Receipt describes the committed observation, not currentness at receipt time.
    body=receipt_body(policy,raw,status,old,revision)
    result=dict(body=body,signature=signature(witness_private,WITNESS+wire(body)).hex())
    pinned_verify(witness_public,policy.witness,WITNESS,body,result["signature"])
    return result
