"""REPO-REMOTE-006. Private loopback signer and fixed, redacted integration runner."""
from argparse import ArgumentParser
from collections import Counter
import contextlib
import ctypes
from datetime import datetime, timezone
from hashlib import file_digest, sha256
import json
import logging
import os
from pathlib import Path
import re
import resource
import subprocess
import sys
import tempfile
from threading import Timer
import time
from urllib.parse import urlsplit

from audit import EXPERIMENT, FIELDS, LANES, LIMIT, SMALL, audit, compare, files, parse_row, payloads, redacted, require

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
BIN = HERE / "bin/Release/net10.0"
DLL = "ChunkShift.Repository.RemoteLab.dll"
REF = "ref-main.head"
OBJECT = re.compile(r"(?:[a-f0-9]{64}\.(?:pack|gen|root|csm)|idx-[a-f0-9]{64}/[a-f0-9]{64}\.(?:gic|gix))")
MAX_LINE = 16 << 10


class Parser(ArgumentParser):
    def error(self, message):
        raise ValueError("Invalid run settings")


def stamp():
    return datetime.now(timezone.utc).isoformat()


def information(tools, sequence, development):
    # Reuse the pinned service builds, hardware description and binary
    # digests. The experiment, source digest and workload are distinct.
    from providers.compare import metadata
    base = metadata(tools, sequence, development)
    commit = base["commit"]
    require(re.fullmatch(r"[a-f0-9]{40}", commit) is not None)
    started = datetime.fromisoformat(base["started_utc"])
    run = f"{EXPERIMENT}/RUN-{started:%Y%m%d}-{sequence:03d}-{commit[:7]}-linux-x64"
    definition = sha256()
    sources = subprocess.check_output([
        "git", "ls-files", "--", "tools/repository-remote-lab", "src/ChunkShift.Repository/Remote",
        "src/ChunkShift.Repository/Verification", "src/ChunkShift.Repository/ChunkShift.Repository.csproj"
    ], cwd=REPO, text=True, stderr=subprocess.DEVNULL).splitlines()
    for name in sorted(sources):
        definition.update(name.encode("ascii") + b"\0" + sha256((REPO / name).read_bytes()).digest())
    binaries = {}
    for name in (DLL, "ChunkShift.Repository.dll", "ChunkShift.dll"):
        with (BIN / name).open("rb") as source:
            binaries[name] = file_digest(source, "sha256").hexdigest()
    sdk = subprocess.check_output(["dotnet", "--version"], cwd=REPO, text=True, stderr=subprocess.DEVNULL).strip()
    require(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", sdk) is not None)
    return {
        "experiment_id": EXPERIMENT, "run_id": run, "development_only": development, "issues": [13, 148],
        "started_utc": started.isoformat(), "commit": commit, "dirty_tree": base["dirty_tree"],
        "definition_sha256": definition.hexdigest(), "providers_sha256": base["definition_sha256"],
        "assemblies_sha256": binaries, "environment": dict(base["environment"], sdk=sdk, dotnet_processors=2,
                                                            mode="Release JIT"),
        "workload": {"id": "local-remote-commit-v2", "request_bytes": LIMIT, "parallelism": 2,
                     "split_endpoint_bytes": SMALL,
                     "metadata_bytes": 8 << 20, "metadata_files": 16, "max_pins": 2,
                     "content_sha256": [sha256(data).hexdigest() for data in payloads()]},
    }


def signed(session, parts, grants):
    op, key, *tail = parts
    reference = key == REF
    require(reference or OBJECT.fullmatch(key) is not None)
    if op == "G" and not tail:
        action = "ref_gets" if reference else "immutable_gets"
        target = session.presign_get(key)
    elif op == "C" and not tail:
        action = "ref_creates" if reference else "immutable_puts"
        target = session.presign_put(key)
    elif op == "U" and reference and len(tail) == 1 and re.fullmatch(r'"[!#-~]{1,510}"', tail[0]):
        action = "ref_updates"
        target = session.presign_put(key, if_match=tail[0])
    else:
        raise ValueError("Unknown signing operation")
    require(target.partition("?")[0] == session.origin + key and len(target) <= MAX_LINE)
    grants[action] += 1
    return target


def exchange(proc, session, lane, *, handoff=None, reader=False):
    uri = urlsplit(session.origin)
    require(uri.scheme == "http" and uri.hostname == "127.0.0.1" and uri.port and not
            (uri.username or uri.password or uri.query or uri.fragment) and uri.path.endswith("/"))
    rows = lane["rows"]
    grants = lane["grants"]

    def reply(value):
        require(value.isascii() and "\n" not in value and "\r" not in value)
        proc.stdin.write(value + "\n")
        proc.stdin.flush()

    reply(session.origin)
    schema, parse = FIELDS, parse_row
    if reader:
        from cold_audit import FIELDS as schema, parse_row as parse
        require(len(handoff) == 1)
        reply(handoff[0])
    for _ in range(160):
        line = proc.stdout.readline(MAX_LINE + 1)
        require(len(line) <= MAX_LINE and line.endswith("\n"))
        fields = line[:-1].split("\t")
        kind = fields[0]
        if fields == ["OK"]:
            require(proc.wait(timeout=10) == 0 and not proc.stdout.read(1))
            return True
        if kind == "H" and handoff is not None and not reader:
            require(not handoff and set(rows) == set(FIELDS) and len(fields) == 4 and
                    fields[1:3] == ["main", "2"] and re.fullmatch(r"[a-f0-9]{64}", fields[3]))
            handoff.append("\t".join(fields[1:]))
        elif kind == "D":
            parse(rows, fields[1:])
        elif kind == "F":
            require(len(fields) == 4 and fields[1] in {"startup", *schema})
            category, status = int(fields[2]), int(fields[3])
            require(1 <= category <= 10 and (status == 0 or 100 <= status <= 599))
            lane["failure"] = dict(phase=fields[1], category=category, status=status)
            return False
        else:
            if reader:
                require(kind == "G" and len(fields) == 2)
                if fields[1].endswith(".pack"):
                    grants["pack_gets"] += 1
            reply(signed(session, fields, grants))
    raise RuntimeError("Too many messages")


def worker(work, mode, session, revision, lane, *, handoff=None):
    space = str(work.parent)
    env = dict(PATH=os.environ["PATH"], HOME=space, TMPDIR=space, DOTNET_CLI_HOME=space,
               DOTNET_EnableDiagnostics="0", DOTNET_PROCESSOR_COUNT="2",
               DOTNET_CLI_TELEMETRY_OPTOUT="1", DOTNET_NOLOGO="1",
               CHUNKSHIFT_REMOTE_REVISION=revision)
    with subprocess.Popen(["dotnet", str(BIN / DLL), mode], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, encoding="ascii", env=env, cwd=work) as proc:
        watchdog = Timer(170, proc.kill)
        watchdog.start()
        try:
            return exchange(proc, session, lane, handoff=handoff, reader=mode.startswith("--cold-"))
        finally:
            watchdog.cancel()
            if proc.poll() is None:
                proc.kill()
                proc.wait()


def exercise(provider, tools, revision):
    from providers import local_session
    lane = dict(started_utc=stamp(), passed=False, rows={}, grants=Counter())
    phase = "service"
    try:
        with local_session(provider, tools=tools) as session, tempfile.TemporaryDirectory() as space:
            phase = "pipe"
            root = Path(space)
            work = root / "work"
            work.mkdir()
            if not worker(work, "--pipe", session, revision, lane):
                return lane
            phase = "audit"
            audit(lane["rows"], lane["grants"])
            phase = "files"
            files(work, lane["rows"])
            phase = "cleanup"
        lane["passed"] = True
    except Exception:
        lane["failure"] = dict(phase=phase)
    finally:
        lane["finished_utc"] = stamp()
    return lane


def reap():
    # Called by the standalone Linux runner only, after both the managed
    # child and the provider group have stopped. A nested service can leave
    # an exited worker behind on hosts whose PID 1 does not wait for it.
    deadline = time.monotonic() + 5
    while True:
        try:
            pid, _ = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return
        if pid == 0:
            require(time.monotonic() < deadline)
            time.sleep(0.02)


def main():
    parser = Parser(description=__doc__)
    parser.add_argument("--tools", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--sequence", type=int, default=1)
    parser.add_argument("--development", action="store_true")
    args = parser.parse_args()
    require(1 <= args.sequence <= 999 and not args.output.exists() and
            not args.output.resolve().is_relative_to(REPO) and args.output.parent.is_dir())
    tools = args.tools.resolve(strict=True)
    with open(os.devnull, "w") as quiet, contextlib.redirect_stderr(quiet), contextlib.redirect_stdout(quiet):
        record = information(tools, args.sequence, args.development)
        # PR_SET_CHILD_SUBREAPER is process-local. Do not rely on an init
        # daemon to reap grandchildren of this disposable runner.
        require(ctypes.CDLL(None).prctl(36, 1, 0, 0, 0) == 0)
        record["lanes"] = {}
        for name in LANES:
            lane = exercise(name, tools, record["commit"])
            record["lanes"][name] = lane
            try:
                reap()
            except Exception:
                lane["passed"] = False
                lane.setdefault("failure", {"phase": "cleanup"})
    passed = all(lane["passed"] for lane in record["lanes"].values())
    if passed:
        try:
            compare(record["lanes"])
        except ValueError:
            passed = False
            record["failure"] = "comparison"
    record.update(finished_utc=stamp(), passed=passed)
    text = json.dumps(record, indent=2, sort_keys=True, allow_nan=False)
    redacted(text)
    with args.output.open("x", encoding="utf-8") as destination:
        destination.write(text + "\n")
    for name, lane in record["lanes"].items():
        print(name, "passed" if lane["passed"] else "failed", lane.get("failure", {}).get("phase", ""))
    return 0 if passed else 1


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    try:
        status = main()
    except Exception:
        print("Trial setup failed", file=sys.stderr)
        status = 2
    sys.exit(status)
