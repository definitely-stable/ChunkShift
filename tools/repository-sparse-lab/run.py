"""REPO-REMOTE-003. One clean source revision and one private output directory per invocation."""

from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import resource
import subprocess
import sys
from tempfile import TemporaryDirectory

from controls import controls, trial
from sink import check, layout, LENGTH, pin, publish, WIDTH

HERE = Path(__file__).resolve().parent
LAB = HERE / "bin/Release/net10.0/ChunkShift.Repository.VerificationLab.dll"
MODES = ("dense", "fresh-sparse", "clone", "copy-punch")
FILES = ("Program.cs", "SparseLab.csproj", "sink.py", "run.py", "controls.py", "audit.py", "README.md")


def command(*args):
    return subprocess.check_output(args, cwd=HERE, text=True, timeout=120).strip()


def fingerprint():
    return {f: sha256((HERE / f).read_bytes()).hexdigest() for f in FILES}


def sha(data):
    return sha256(data).hexdigest()


def fixture(root):
    # The worker is an independent process. Its hashes bind the exact checked input bytes.
    data = json.loads(command("dotnet", str(LAB), str(root)))
    basis, verified = [(root / name).read_bytes() for name in ("base", "verified")]
    check(len(basis) == len(verified) == LENGTH and sha(basis) == data["first"] and sha(verified) == data["second"],
          "Worker output identity")
    changed = [i for i in range(33) if basis[i*WIDTH:(i+1)*WIDTH] != verified[i*WIDTH:(i+1)*WIDTH]]
    zeros = [i for i in range(33) if not any(verified[i*WIDTH:(i+1)*WIDTH])]
    check(zeros == [1, 2, 8, 12, 13, 14, 23, 30, 32] and changed == sorted(zeros + [3, 10, 19, 26]),
          "Unexpected extent profile")
    check(basis[4*WIDTH:5*WIDTH] == basis[31*WIDTH:32*WIDTH] and
          verified[3*WIDTH:4*WIDTH] == basis[16*WIDTH:17*WIDTH] and
          verified[10*WIDTH:11*WIDTH] == basis[18*WIDTH:19*WIDTH], "Seed occurrences")
    return data, basis, verified


def exercise(root, record, save):
    data, basis, verified = fixture(root)
    source = root / "base"
    original = pin(source.lstat())
    record.update(fixture=data, seedLayout=layout(source), rows=[])
    save()
    for sample in range(len(MODES)):
        for position, mode in enumerate(MODES[sample:] + MODES[:sample]):
            with trial(root, basis) as (job, selected):
                metrics = publish(job, source, basis, verified, selected, mode)
                output = (job / "output").read_bytes()
                check(output == verified and pin(source.lstat()) == original and source.read_bytes() == basis and
                      not (job / "pending").exists(), "Publication or base mismatch")
                check(metrics["writeBytes"] + metrics["reused"] + metrics["punched"] + metrics["skipped"] ==
                      LENGTH * (1 + (mode == "copy-punch")), "Write accounting")
                record["rows"].append(dict(round=sample + 1, position=position + 1, sha256=sha(output), **metrics))
                save()
    record["controls"] = controls(root, source, basis, verified)
    check(source.read_bytes() == basis and pin(source.lstat()) == original, "Seed changed after controls")
    check(len(record["controls"]) == 34, "Missing control")
    record.update(peakKiB=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                  baseUnchanged=True, allEqual=True, status="verified")


def main():
    if len(sys.argv) != 3 or not sys.argv[2].isascii() or not sys.argv[2].isdigit() or len(sys.argv[2]) != 3:
        raise SystemExit("usage: python3.14 -B run.py PRIVATE_SCRATCH_PARENT NNN")
    check(platform.system() == "Linux" and platform.machine() == "x86_64", "Linux x86-64 ABI required")
    parent = Path(sys.argv[1]).resolve(strict=True)
    check(not parent.is_relative_to(HERE.parents[1]), "Use private scratch outside the worktree")
    revision = command("git", "rev-parse", "HEAD")
    check(not command("git", "status", "--porcelain"), "Require a clean tree")
    now = datetime.now(timezone.utc)
    name = f"RUN-{now:%Y%m%d}-{sys.argv[2]}-{revision[:7]}-linux-x64"
    output = parent / name
    output.mkdir(mode=0o700)
    hashes = fingerprint()
    record = dict(experiment="REPO-REMOTE-003", run="REPO-REMOTE-003/" + name, issue=148,
                  commit=revision, dirty=False, start=now.isoformat(), source=hashes,
                  definitionSha256=sha(json.dumps(hashes, sort_keys=True).encode()),
                  binaries={p.name: sha(p.read_bytes()) for p in LAB.parent.glob("*.dll")},
                  sdk=command("dotnet", "--version"), runtimes=command("dotnet", "--list-runtimes").splitlines(),
                  jit="net10.0 Release", python=platform.python_version(), machine=platform.machine(),
                  os=platform.freedesktop_os_release().get("PRETTY_NAME"), kernel=platform.release(),
                  cpu=next((x.split(":")[-1].strip() for x in Path("/proc/cpuinfo").read_text().splitlines()
                            if x.startswith("model name")), None), affinity=sorted(os.sched_getaffinity(0)),
                  fs=command("stat", "-fc", "%T", str(output)), block=os.statvfs(output).f_frsize,
                  command=f"python3.14 -B run.py PRIVATE_SCRATCH_PARENT {sys.argv[2]}",
                  samples=4, isolation="one worker export, rotated order, fresh output per trial",
                  raw="record.json", status="incomplete")

    def save():
        stage = output / ".record"
        stage.write_text(json.dumps(record, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        stage.replace(output / "record.json")

    save()
    try:
        with TemporaryDirectory(dir=output) as temp:
            exercise(Path(temp), record, save)
    except Exception as error:
        record.update(status="failed", failure=f"{type(error).__name__}: {error}")
        raise
    finally:
        record["end"] = datetime.now(timezone.utc).isoformat()
        save()
    print(record["run"], record["status"])


if __name__ == "__main__":
    main()
