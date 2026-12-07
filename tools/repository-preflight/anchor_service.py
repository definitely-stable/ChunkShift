"""Tools-only bounded wire and transaction contract for the anchor service."""
from dataclasses import asdict
import hashlib
from pathlib import Path
import re
import sqlite3
import struct

from checkpoint_provider import parse, shape, wire
from durable_trust import domain_id
from external_anchor import (decode_record, record_digest, transition, parse_log,
                             signature, MAX_RECORDS)
from recovery_proposal import require

DOMAIN = b"ChunkShift.AnchorServiceLab.v1\0"
LIMIT = 4096
SLOTS = frozenset(f"case-{i}-{mode}" for i in range(6) for mode in ("race", "lost"))
ROLES = ("owner", "writer-a", "writer-b", "reader", "foreign")
STATUSES = ("ok", "missing", "conflict", "denied", "invalid")


def request_shape(request):
    require(type(request) is dict and request.get("op") in ("read", "genesis", "advance"),
            "invalid operation")
    op = request["op"]
    keys = ("op", "slot", "challenge") + (("record",) if op != "read" else ())
    shape(request, keys + (("expected",) if op == "advance" else ()))
    require(type(request["slot"]) is str and request["slot"] in SLOTS and
            domain_id(request["challenge"]), "invalid slot or challenge")
    if op != "read":
        decode_record(request["record"])
    if op == "advance":
        require(domain_id(request["expected"]), "invalid expected digest")
    return request


def permitted(role, op):
    return ((role in ("owner", "writer-a", "writer-b", "reader") and op == "read") or
            (role == "owner" and op == "genesis") or
            (role in ("writer-a", "writer-b") and op == "advance"))


def exact_read(sock, count, allow_empty=False):
    data = bytearray()
    while len(data) < count:
        part = sock.recv(count-len(data))
        if not part:
            if allow_empty and not data:
                return None
            require(False, "truncated frame")
        data.extend(part)
    return bytes(data)


def receive(sock, allow_empty=False):
    head = exact_read(sock, 4, allow_empty)
    if head is None:
        return None
    size = struct.unpack(">I", head)[0]
    require(0 < size <= LIMIT, "invalid frame extent")
    return parse(exact_read(sock, size))


def send(sock, value):
    raw = wire(value)
    require(0 < len(raw) <= LIMIT, "invalid frame extent")
    sock.sendall(struct.pack(">I", len(raw)) + raw)


def reply_body(request, peer, status, record):
    request_shape(request)
    require(domain_id(peer) and status in STATUSES and
            ((record is not None) == (status == "ok")), "invalid reply")
    return dict(request_sha256=hashlib.sha256(wire(request)).hexdigest(),
                challenge=request["challenge"], client=peer, status=status,
                record=None if record is None else asdict(record))


def signed_reply(private, request, peer, status, record):
    body = reply_body(request, peer, status, record)
    return dict(body=body, signature=signature(private, DOMAIN+wire(body)).hex())


def verify_reply(public, request, peer, response):
    shape(response, ("body", "signature"))
    body = response["body"]
    shape(body, ("request_sha256", "challenge", "client", "status", "record"))
    record = None if body["record"] is None else decode_record(body["record"])
    require(body == reply_body(request, peer, body["status"], record), "reply binding differs")
    text = response["signature"]
    require(type(text) is str and re.fullmatch(r"[0-9a-f]{128}", text) is not None,
            "invalid response signature")
    signature(public, DOMAIN+wire(body), bytes.fromhex(text))
    return body["status"], record


def connect(path):
    # No implicit database creation. A missing database must fail closed.
    db = sqlite3.connect(Path(path).resolve().as_uri()+"?mode=rw", uri=True,
                         timeout=5, isolation_level=None)
    db.execute("PRAGMA synchronous=FULL")
    require(db.execute("PRAGMA synchronous").fetchone()==(2,) and
            db.execute("PRAGMA journal_mode").fetchone()==("delete",), "unsafe SQLite profile")
    return db


def initialize(path):
    require(not path.exists(), "database already exists")
    db = sqlite3.connect(path, isolation_level=None)
    try:
        require(db.execute("PRAGMA journal_mode=DELETE").fetchone()==("delete",), "journal mode differs")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("CREATE TABLE anchor(slot TEXT PRIMARY KEY, head TEXT NOT NULL, history BLOB NOT NULL)")
    finally:
        db.close()


def operate(path, role, request):
    """Single transaction per call; lock acquired before the exact comparison.

    Only the trusted owner chooses genesis; no re-enrollment or implicit retry.
    A conflict is a definitive compare failure, not an I/O/transport failure.
    """
    request_shape(request)
    op, slot = request["op"], request["slot"]
    if not permitted(role, op):
        return "denied", None, None
    db = connect(path)
    try:
        db.execute("BEGIN" if op=="read" else "BEGIN IMMEDIATE")
        row = db.execute("SELECT head,history FROM anchor WHERE slot=?", (slot,)).fetchone()
        old = None
        if row is not None:
            head, raw = row
            records = parse_log(raw)
            old = records[-1]
            require(head == record_digest(old), "stored digest differs")
        status, result, committed = "missing", None, None
        if op == "read":
            if old is not None:
                status, result = "ok", old
        elif op == "genesis":
            if old is not None:
                status = "conflict"
            else:
                new = decode_record(request["record"])
                transition(None, new)
                history = wire(asdict(new))+b"\n"
                db.execute("INSERT INTO anchor VALUES(?,?,?)",(slot,record_digest(new),history))
                status, result, committed = "ok", new, history
        elif old is not None:
            if request["expected"] != head:
                status = "conflict"
            else:
                new = decode_record(request["record"])
                # No mutation if new identity or monotone chain is invalid.
                from intent_model import InvalidIntent
                try:
                    transition(old,new)
                except InvalidIntent:
                    status = "invalid"
                else:
                    require(len(records)<MAX_RECORDS,"anchor log exhausted")
                    history = raw+wire(asdict(new))+b"\n"
                    changed = db.execute("UPDATE anchor SET head=?,history=? WHERE slot=? AND head=? AND history=?",
                                         (record_digest(new),history,slot,head,raw))
                    require(changed.rowcount==1,"anchor CAS write differs")
                    status, result, committed = "ok", new, history
        db.execute("COMMIT")
        return status, result, committed
    finally:
        db.close()
