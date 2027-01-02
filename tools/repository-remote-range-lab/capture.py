"""One receipt-scoped local trial per service. Never persist signing or address data."""
from collections import Counter
import contextlib
import ctypes
from datetime import datetime
from hashlib import sha256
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

import scope
from scope import BUDGETS, HERE, LANES, require
from run import DLL, MAX_LINE, Parser, REF, REPO, reap, signed, stamp

BIN = HERE / "bin/Release/net10.0"


def information(tools, sequence):
    from providers.compare import metadata
    base = metadata(tools, sequence, False)
    scope.current_provider(base["definition_sha256"], base["environment"])
    require(base["dirty_tree"] is False)
    commit = base["commit"]
    require(re.fullmatch(r"[a-f0-9]{40}", commit) is not None)
    started = datetime.fromisoformat(base["started_utc"])
    run = f"{scope.EXPERIMENT}/RUN-{started:%Y%m%d}-{sequence:03d}-{commit[:7]}-linux-x64"
    definition = sha256()
    paths = [HERE.relative_to(REPO), scope.LAB.relative_to(REPO), "src/ChunkShift", "src/ChunkShift.Repository",
             "Directory.Build.props", "Directory.Packages.props"]
    files = subprocess.check_output(["git", "ls-files", "--", *paths], cwd=REPO, text=True).splitlines()
    for path in sorted(files):
        definition.update(path.encode("ascii") + b"\0" + sha256((REPO / path).read_bytes()).digest())
    binaries = {name: sha256((BIN / name).read_bytes()).hexdigest()
                for name in (DLL, "ChunkShift.Repository.dll", "ChunkShift.dll")}
    sdk = subprocess.check_output(["dotnet", "--version"], cwd=REPO, text=True).strip()
    require(re.fullmatch(r"11\.[0-9]+\.[0-9]+", sdk) is not None)
    return dict(experiment_id=scope.EXPERIMENT, issues=[13, 148], run_id=run, commit=commit, dirty_tree=False,
                started_utc=base["started_utc"], workload=scope.WORKLOAD, definition_sha256=definition.hexdigest(),
                providers_sha256=scope.PROVIDERS, assemblies_sha256=binaries,
                environment=dict(base["environment"], sdk=sdk, dotnet_processors=1, mode="Release JIT"))


class Ledger:
    """Only the fixed publication roles may write. Readers cannot name unknown objects."""
    def __init__(self):
        self.phase = None
        self.grants = {}
        self.reads = {}
        self.inventory = set()

    def begin(self, name):
        if self.phase:
            require(self.grants[self.phase] == BUDGETS[self.phase])
        require(name == tuple(BUDGETS)[len(self.grants)])
        if name in ("publish1", "advance2"):
            self.inventory.clear()
        self.phase = name
        self.grants[name] = Counter()
        self.reads[name] = set()

    def allow(self, op, key):
        phase = self.phase
        require(op in ("G", "C", "U") and phase in BUDGETS)
        kind = "ref" if key == REF else Path(key).suffix[1:]
        role = {"G": "", "C": "create_", "U": "update_"}[op] + kind
        counts = self.grants[phase]
        require(counts[role] < BUDGETS[phase].get(role, 0))
        if "ref" in BUDGETS[phase] and counts["ref"] == 0:
            require(key == REF and op == "G")
        if key == REF and op == "G" and counts["ref"] == 1:
            require(counts + Counter(ref=1) == BUDGETS[phase])
        if key != REF:
            if op == "C":
                require(key not in self.inventory)
                self.inventory.add(key)
            else:
                require(op == "G" and key in self.inventory and key not in self.reads[phase])
                self.reads[phase].add(key)
        elif op != "G":
            require(self.reads[phase] == self.inventory and len(self.inventory) == 12 and counts["ref"] == 1)
        counts[role] += 1


def exchange(proc, session, lane, ledger):
    def reply(value):
        require(value.isascii() and len(value) <= MAX_LINE and "\n" not in value and "\r" not in value)
        proc.stdin.write(value + "\n")
        proc.stdin.flush()

    reply(session.origin)
    for _ in range(160):
        line = proc.stdout.readline(MAX_LINE + 1)
        require(len(line) <= MAX_LINE and line.endswith("\n"))
        fields = line[:-1].split("\t")
        kind = fields[0]
        if fields == ["OK"]:
            require(proc.wait(timeout=10) == 0 and not proc.stdout.read(1))
            require(ledger.grants == BUDGETS and ledger.reads["moving"] == ledger.reads["cold"])
            return True
        if kind == "P" and len(fields) == 2:
            ledger.begin(fields[1])
        elif kind == "D":
            require(fields[1] == ledger.phase or (ledger.phase is None and fields[1] in ("runtime", "fixture")))
            scope.parse(lane["rows"], fields[1:])
        elif kind == "F":
            require(len(fields) == 4 and fields[1] in {"startup", "fixture", "rebuild", *BUDGETS})
            category, status = map(int, fields[2:])
            require(1 <= category <= 10 and (status == 0 or 100 <= status <= 599))
            lane["failure"] = dict(phase=fields[1], category=category, status=status)
            return False
        else:
            ledger.allow(kind, fields[1])
            reply(signed(session, fields, Counter()))
    raise ValueError("Exceeded fixed message budget")


def exercise(provider, tools, revision):
    from providers import local_session
    ledger = Ledger()
    lane = dict(started_utc=stamp(), passed=False, grants=ledger.grants, rows={})
    phase = "service"
    try:
        with local_session(provider, tools=tools) as session, tempfile.TemporaryDirectory() as space:
            phase = "worker"
            work = Path(space) / "work"
            work.mkdir()
            env = dict(PATH=os.environ["PATH"], HOME=space, TMPDIR=space, DOTNET_CLI_HOME=space,
                       DOTNET_EnableDiagnostics="0", DOTNET_PROCESSOR_COUNT="1", DOTNET_NOLOGO="1",
                       DOTNET_CLI_TELEMETRY_OPTOUT="1", CHUNKSHIFT_REMOTE_REVISION=revision)
            with subprocess.Popen(["dotnet", str(BIN / DLL), "--scope"], cwd=work, env=env,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, encoding="ascii") as proc:
                timer = Timer(170, proc.kill)
                timer.start()
                try:
                    if not exchange(proc, session, lane, ledger):
                        return lane
                finally:
                    timer.cancel()
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait()
            phase = "counters"
            scope.audit(lane)
            phase = "files"
            scope.files(work, lane["rows"], ledger.reads)
            phase = "cleanup"
        lane["passed"] = True
    except Exception:
        lane["failure"] = dict(phase=phase, role=ledger.phase)
    finally:
        lane["finished_utc"] = stamp()
    return lane


def main():
    parser = Parser(description=__doc__)
    parser.add_argument("--tools", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--sequence", type=int, required=True)
    args = parser.parse_args()
    require(1 <= args.sequence <= 999 and not args.output.exists() and
            not args.output.resolve().is_relative_to(REPO) and args.output.parent.is_dir())
    tools = args.tools.resolve(strict=True)
    with open(os.devnull, "w") as quiet, contextlib.redirect_stderr(quiet), contextlib.redirect_stdout(quiet):
        record = information(tools, args.sequence)
        require(ctypes.CDLL(None).prctl(36, 1, 0, 0, 0) == 0)
        record["lanes"] = {}
        for name in LANES:
            lane = exercise(name, tools, record["commit"])
            record["lanes"][name] = lane
            try:
                reap()
            except Exception:
                lane.update(passed=False, failure=dict(phase="cleanup"))
    record.update(finished_utc=stamp(), passed=all(v["passed"] for v in record["lanes"].values()))
    if record["passed"]:
        try:
            scope.decision(record)
        except Exception:
            record.update(passed=False, failure="comparison")
    text = json.dumps(record, indent=2, sort_keys=True, allow_nan=False)
    scope.redacted(text)
    with args.output.open("x", encoding="utf-8") as destination:
        destination.write(text + "\n")
    for name, lane in record["lanes"].items():
        print(name, "passed" if lane["passed"] else "failed", lane.get("failure", {}).get("phase", ""))
    return 0 if record["passed"] else 1


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    try:
        status = main()
    except Exception:
        print("Scoped trial setup failed", file=sys.stderr)
        status = 2
    sys.exit(status)
