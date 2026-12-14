"""Disposable, bounded SQLite protected-ref experiment. Not a product backend."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3

SCOPE = "repo/ref/main"
FIELDS = ("scope", "owner", "epoch", "op", "expected_ref", "expected_revision", "candidate")
OWNERS = ("A", "B")
GENS = ("g0", "gA", "gB")
OPS = ("opA", "opB")
SCHEMA = """
CREATE TABLE resource (
  singleton INTEGER PRIMARY KEY CHECK(singleton=1),
  owner TEXT NOT NULL CHECK(owner IN ('','A','B')),
  epoch INTEGER NOT NULL CHECK(epoch BETWEEN 0 AND 2),
  ref TEXT NOT NULL CHECK(ref IN ('g0','gA','gB')),
  revision INTEGER NOT NULL CHECK(revision BETWEEN 0 AND 2),
  CHECK((epoch=0)=(owner=''))
) STRICT;
CREATE TABLE grants (
  epoch INTEGER PRIMARY KEY CHECK(epoch BETWEEN 1 AND 2),
  owner TEXT NOT NULL CHECK(owner IN ('A','B'))
) STRICT;
CREATE TABLE prepared (
  candidate TEXT PRIMARY KEY CHECK(candidate IN ('gA','gB')),
  parent TEXT NOT NULL CHECK(parent IN ('g0','gA','gB')),
  revision INTEGER NOT NULL CHECK(revision BETWEEN 0 AND 2)
) STRICT;
CREATE TABLE operations (
  op TEXT PRIMARY KEY CHECK(op IN ('opA','opB')),
  scope TEXT NOT NULL CHECK(scope='repo/ref/main'),
  owner TEXT NOT NULL CHECK(owner IN ('A','B')),
  epoch INTEGER NOT NULL REFERENCES grants(epoch),
  expected_ref TEXT NOT NULL CHECK(expected_ref IN ('g0','gA','gB')),
  expected_revision INTEGER NOT NULL CHECK(expected_revision BETWEEN 0 AND 1),
  candidate TEXT NOT NULL UNIQUE REFERENCES prepared(candidate),
  revision INTEGER NOT NULL UNIQUE CHECK(revision=expected_revision+1)
) STRICT;
INSERT INTO resource VALUES(1,'',0,'g0',0);
"""


def wire(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("ascii")


def pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def decode(raw):
    if len(raw) > 4096:
        raise ValueError("request cap")
    obj = json.loads(raw, object_pairs_hook=pairs)
    if wire(obj) != raw:
        raise ValueError("noncanonical request")
    return obj


def valid_request(arg):
    return (type(arg) is dict and set(arg) == set(FIELDS)
            and all(type(arg[k]) is str for k in FIELDS if k not in ("epoch", "expected_revision"))
            and arg["scope"] == SCOPE and arg["owner"] in OWNERS
            and type(arg["epoch"]) is int and 1 <= arg["epoch"] <= 2
            and arg["op"] in OPS and arg["expected_ref"] in GENS
            and type(arg["expected_revision"]) is int and 0 <= arg["expected_revision"] <= 2
            and arg["candidate"] in GENS[1:])


def validate(command):
    if type(command) is not dict or set(command) != {"mode", "arg"}:
        return False
    mode, arg = command["mode"], command["arg"]
    if mode == "activate":
        return type(arg) is str and arg in OWNERS
    if mode == "prepare":
        return type(arg) is str and arg in GENS[1:]
    return mode in ("normal", "reconcile") and valid_request(arg)


def connect(path, readonly=False, timeout_ms=10000, *, synchronous="FULL"):
    if type(synchronous) is not str or synchronous not in ("FULL", "EXTRA"):
        raise ValueError("unsupported experiment synchronous mode")
    sync_value = {"FULL": 2, "EXTRA": 3}[synchronous]
    # Explicit SQL transactions, not Python's implicit transaction management.
    uri = Path(path).resolve().as_uri() + ("?mode=ro" if readonly else "?mode=rw")
    db = sqlite3.connect(uri, uri=True, isolation_level=None, timeout=timeout_ms / 1000)
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=" + synchronous)
        db.execute("PRAGMA query_only=" + ("ON" if readonly else "OFF"))
        cfg = {"journal_mode": db.execute("PRAGMA journal_mode").fetchone()[0],
               "synchronous": db.execute("PRAGMA synchronous").fetchone()[0],
               "foreign_keys": db.execute("PRAGMA foreign_keys").fetchone()[0],
               "query_only": db.execute("PRAGMA query_only").fetchone()[0],
               "busy_timeout": db.execute("PRAGMA busy_timeout").fetchone()[0]}
        if cfg != dict(journal_mode="delete", synchronous=sync_value, foreign_keys=1,
                       query_only=int(readonly), busy_timeout=timeout_ms):
            raise RuntimeError("unexpected SQLite configuration: " + repr(cfg))
        return db, cfg
    except BaseException:
        db.close()
        raise


def initialize(path):
    # Never create or reset an existing database via an operation.
    with Path(path).open("xb"):
        pass
    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        if db.execute("PRAGMA journal_mode=DELETE").fetchone() != ("delete",):
            raise RuntimeError("DELETE mode unavailable")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript("BEGIN IMMEDIATE;\n" + SCHEMA + "\nCOMMIT;")
    db, _ = connect(path)
    db.close()


def read_binding(db, op):
    return db.execute("""SELECT scope,owner,epoch,op,expected_ref,expected_revision,candidate
                         FROM operations WHERE op=?""", (op,)).fetchone()


def transaction(db, mode, arg, hook):
    owner, epoch, ref, revision = db.execute(
        "SELECT owner,epoch,ref,revision FROM resource WHERE singleton=1").fetchone()
    if mode == "activate":
        if epoch == 2:
            return "DENIED"
        db.execute("INSERT INTO grants VALUES(?,?)", (epoch+1, arg))
        hook("after-grant")
        changed = db.execute("UPDATE resource SET owner=?,epoch=? WHERE singleton=1 AND epoch=? AND owner=?",
                             (arg, epoch+1, epoch, owner)).rowcount
        if changed != 1:
            raise RuntimeError("activation CAS mismatch")
        return "ACTIVATED"
    if mode == "prepare":
        if db.execute("SELECT 1 FROM prepared WHERE candidate=?", (arg,)).fetchone():
            return "DENIED"
        db.execute("INSERT INTO prepared VALUES(?,?,?)", (arg, ref, revision))
        return "PREPARED"
    if read_binding(db, arg["op"]) is not None:
        return "RECONCILE_REQUIRED"
    if (arg["owner"], arg["epoch"]) != (owner, epoch):
        return "STALE"
    if (arg["expected_ref"], arg["expected_revision"]) != (ref, revision):
        return "CONFLICT"
    candidate = arg["candidate"]
    prepared = db.execute("SELECT parent,revision FROM prepared WHERE candidate=?", (candidate,)).fetchone()
    if (prepared != (ref, revision) or candidate == ref or
            db.execute("SELECT 1 FROM operations WHERE candidate=?", (candidate,)).fetchone()):
        return "INCOMPLETE_OR_REUSED"
    changed = db.execute("""UPDATE resource SET ref=?, revision=revision+1
                            WHERE singleton=1 AND owner=? AND epoch=? AND ref=? AND revision=?""",
                         (candidate, owner, epoch, ref, revision)).rowcount
    if changed != 1:
        raise RuntimeError("publication CAS mismatch")
    hook("after-ref")
    db.execute("""INSERT INTO operations
                  (scope,owner,epoch,op,expected_ref,expected_revision,candidate,revision)
                  VALUES(?,?,?,?,?,?,?,?)""", tuple(arg[k] for k in FIELDS)+(revision+1,))
    hook("after-record")
    return "MODEL_COMMITTED"


def operate(path, command, hook=lambda phase: None, timeout_ms=10000, *, synchronous="FULL"):
    cfg = None
    if not validate(command):
        return dict(status="DENIED", sqlite_error=None, error_stage=None, config=None)
    mode, arg = command["mode"], command["arg"]
    stage = "connect"
    try:
        db, cfg = connect(path, mode == "reconcile", timeout_ms, synchronous=synchronous)
        with closing(db):
            if mode == "reconcile":
                stage = "reconcile"
                old = read_binding(db, arg["op"])
                status = ("UNKNOWN" if old is None else
                          "HISTORICAL_COMMIT" if old == tuple(arg[k] for k in FIELDS)
                          else "BINDING_CONFLICT")
            else:
                hook("before-begin")
                stage = "begin"
                db.execute("BEGIN IMMEDIATE")
                stage = "transaction"
                hook("locked")
                status = transaction(db, mode, arg, hook)
                if status in ("ACTIVATED", "PREPARED", "MODEL_COMMITTED"):
                    hook("before-commit")
                    stage = "commit"
                    db.execute("COMMIT")
                    hook("after-commit")
                else:
                    stage = "rollback"
                    db.execute("ROLLBACK")
        return dict(status=status, sqlite_error=None, error_stage=None, config=cfg)
    except sqlite3.Error as exc:
        # Never convert a storage exception into a semantic CAS rejection.
        # Closing the connection may roll back an open transaction; COMMIT
        # outcome is not inferred here, and no retry is attempted.
        return dict(status="UNKNOWN", sqlite_error=exc.sqlite_errorname, error_stage=stage, config=cfg)
