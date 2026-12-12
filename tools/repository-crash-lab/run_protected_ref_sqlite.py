#!/usr/bin/env python3
"""Real local process competition and controlled cuts. Disposable databases only."""
import argparse
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import platform
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "repository-preflight"))
import protected_ref_sqlite as backend
from protected_ref_plan import plan, evaluate, NONCLAIMS, QUALIFICATION
from resource_fencing_oracle import initial, invariant

HERE = Path(__file__).resolve()


def need(ok, message):
    if not ok:
        raise AssertionError(message)


def worker(db, markers, phase, timeout):
    raw = sys.stdin.buffer.readline(4098)
    need(raw.endswith(b"\n"), "request framing")
    command = backend.decode(raw[:-1])
    (markers / "ready").touch(exist_ok=False)
    need(sys.stdin.buffer.read(1) == b"G", "missing release")

    def hook(name):
        if name == phase:
            (markers / name).touch(exist_ok=False)
            need(sys.stdin.buffer.read(1) == b"R", "missing hold release")
    reply = backend.operate(db, command, hook, timeout)
    sys.stdout.buffer.write(backend.wire(reply) + b"\n")


def observe(path):
    # Independent SQL projection, not the backend's transition implementation.
    # A fresh RW SQLite open can perform native hot-journal recovery; this
    # observation is not a physically read-only recovery primitive.
    db = sqlite3.connect(path.resolve().as_uri()+"?mode=rw", uri=True, isolation_level=None)
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN")
        need(db.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "integrity")
        need(db.execute("PRAGMA foreign_key_check").fetchall() == [], "foreign keys")
        rows = db.execute("SELECT singleton,owner,epoch,ref,revision FROM resource").fetchall()
        need(len(rows) == 1 and rows[0][0] == 1, "singleton")
        _, owner, epoch, ref, revision = rows[0]
        grants = [dict(scope="repo/ref/main", owner=o, epoch=e)
                  for e, o in db.execute("SELECT epoch,owner FROM grants ORDER BY epoch")]
        prepared = [list(row) for row in db.execute("SELECT candidate,parent,revision FROM prepared ORDER BY candidate")]
        records = []
        for s,o,e,op,p,v,c,rev in db.execute("""SELECT scope,owner,epoch,op,expected_ref,
                                                 expected_revision,candidate,revision FROM operations ORDER BY revision"""):
            records.append(dict(request=dict(scope=s,owner=o,epoch=e,op=op,expected_ref=p,
                                             expected_revision=v,candidate=c),revision=rev))
        state = dict(owner=owner,epoch=epoch,ref=ref,revision=revision,
                     grants=grants,prepared=prepared,records=records)
        invariant(state)
        db.execute("COMMIT")
        return state
    finally:
        db.close()


def wait_marker(proc, path):
    deadline = time.monotonic() + 20
    while not path.exists():
        need(proc.poll() is None and time.monotonic() < deadline, "missing " + str(path))
        time.sleep(.005)


def launch(db, folder, command, phase="none", timeout=10000):
    folder.mkdir()
    proc = subprocess.Popen([sys.executable, "-B", str(HERE), "--worker", str(db),
                             str(folder), phase, str(timeout)], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    proc.stdin.write(backend.wire(command)+b"\n")
    proc.stdin.flush()
    return proc, folder


def release(handle, token=b"G"):
    proc, folder = handle
    if token == b"G":
        wait_marker(proc, folder/"ready")
    proc.stdin.write(token)
    proc.stdin.flush()


def collect(handle, killed=False):
    proc, folder = handle
    stdout, stderr = proc.communicate(timeout=25)
    need(not stderr, "worker stderr: " + stderr.decode(errors="replace"))
    if killed:
        need(proc.returncode != 0 and not stdout, "killed worker returned a reply")
        reply = None
    else:
        need(proc.returncode == 0 and stdout.endswith(b"\n"), "worker failed")
        reply = backend.decode(stdout[:-1])
    return dict(pid=proc.pid, exitcode=proc.returncode, reply=reply,
                markers=sorted(x.name for x in folder.iterdir()),
                status="UNKNOWN" if killed else reply["status"])


def cleanup(handles):
    for proc, _ in handles:
        if proc.poll() is None:
            proc.kill()
            proc.communicate(timeout=10)


def identity(target):
    need(0 < target.stat().st_size <= 1024*1024, "image size")
    data = target.read_bytes()
    return dict(name=target.name, bytes=len(data), sha256=sha256(data).hexdigest())


def save(path, target):
    need(0 < path.stat().st_size <= 1024*1024, "image size before copy")
    shutil.copyfile(path, target)
    return identity(target)


def snapshot_database(path, target):
    # A non-hot rollback journal may legally remain after a killed process.
    # Produce a standalone logical database image without deleting a journal
    # or changing the resource. The raw pre-recovery bytes are kept separately.
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as src:
        with closing(sqlite3.connect(target)) as dst:
            src.backup(dst, pages=16)
    return identity(target)


def run(out):
    out.mkdir(parents=True, exist_ok=False)
    archive = out/"databases"
    archive.mkdir()
    rows = []
    with tempfile.TemporaryDirectory() as work:
        for scenario, specs in plan().items():
            folder = Path(work)/scenario
            folder.mkdir()
            db = folder/"resource.db"
            backend.initialize(db)
            before = observe(db)
            need(before == initial(), "initial state")
            for number, spec in enumerate(specs):
                label, kind, commands = spec["label"], spec["kind"], spec["commands"]
                prefix = scenario+"-"+str(number)
                handles = []
                crash_image = []
                try:
                    if kind == "not-dispatched":
                        calls = []
                    elif kind == "race":
                        for i, cmd in enumerate(commands):
                            handles.append(launch(db, folder/(prefix+"-"+str(i)), cmd))
                        for proc, markers in handles:
                            wait_marker(proc, markers/"ready")
                        for handle in handles:
                            release(handle)
                        calls = [collect(h) for h in handles]
                    elif kind == "busy":
                        handles.append(launch(db, folder/(prefix+"-0"), commands[0], "locked"))
                        release(handles[0])
                        wait_marker(handles[0][0], handles[0][1]/"locked")
                        handles.append(launch(db, folder/(prefix+"-1"), commands[1], timeout=0))
                        release(handles[1])
                        loser = collect(handles[1])
                        need(handles[0][0].poll() is None, "lock owner exited early")
                        release(handles[0], b"R")
                        calls = [collect(handles[0]), loser]
                    else:
                        phase = spec["phase"] or "none"
                        handles.append(launch(db, folder/(prefix+"-0"), commands[0], phase))
                        release(handles[0])
                        if kind == "kill":
                            wait_marker(handles[0][0], handles[0][1]/phase)
                            handles[0][0].kill()
                            calls = [collect(handles[0], killed=True)]
                            # Preserve closed-process pre-recovery bytes separately.
                            for source, suffix in ((db,".crash.db"),(Path(str(db)+"-journal"),".crash.journal")):
                                if source.exists():
                                    crash_image.append(save(source, archive/(prefix+suffix)))
                        else:
                            calls = [collect(handles[0])]
                finally:
                    cleanup(handles)
                after = observe(db)
                statuses = [c["status"] for c in calls] or ["UNKNOWN"]
                need(after == evaluate(before, spec, statuses), "oracle mismatch "+prefix)
                post_observe_journal = Path(str(db)+"-journal").exists()
                snapshot = snapshot_database(db, archive/(prefix+".db"))
                row = dict(scenario=scenario, number=number, spec=spec, before=before, after=after,
                           calls=calls, statuses=statuses, snapshot=snapshot, crash_image=crash_image,
                           post_observe_journal=post_observe_journal,
                           **NONCLAIMS)
                rows.append(row)
                before = after
    with (out/"cases.jsonl").open("xb") as f:
        for row in rows:
            f.write(backend.wire(row)+b"\n")
    summary = dict(commit=subprocess.check_output(["git","rev-parse","HEAD"],text=True).strip(),
                   system=platform.system(),machine=platform.machine(),
                   python=platform.python_version(),sqlite=sqlite3.sqlite_version,
                   qualification=QUALIFICATION,scenarios=len(plan()),rows=len(rows),
                   workers=sum(len(r["calls"]) for r in rows),
                   kills=sum(r["spec"]["kind"]=="kill" for r in rows),
                   races=sum(r["spec"]["kind"]=="race" for r in rows),
                   busy=sum(r["spec"]["kind"]=="busy" for r in rows),
                   **NONCLAIMS)
    need((summary["scenarios"],summary["rows"],summary["workers"],summary["kills"],summary["races"],summary["busy"]) == (10,63,64,5,1,1), "frozen population")
    (out/"summary.json").write_bytes(backend.wire(summary)+b"\n")
    with (out/"sha256.txt").open("x", encoding="ascii", newline="\n") as f:
        for path in sorted(p for p in out.rglob("*") if p.is_file() and p.name!="sha256.txt"):
            f.write(sha256(path.read_bytes()).hexdigest()+"  "+path.relative_to(out).as_posix()+"\n")
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    if len(sys.argv)>1 and sys.argv[1]=="--worker":
        worker(Path(sys.argv[2]),Path(sys.argv[3]),sys.argv[4],int(sys.argv[5]))
    else:
        p=argparse.ArgumentParser()
        p.add_argument("--output",required=True,type=Path)
        run(p.parse_args().output)
