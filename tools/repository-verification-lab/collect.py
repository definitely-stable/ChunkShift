"""Collect paired, single-process-per-mode REPO-VERIFY-002 samples from clean sources."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys

from qualify_stack import ROOT, LAB, STACK, fingerprint

EXPERIMENT = "REPO-VERIFY-002"
PROJECT = "ChunkShift.Repository.VerificationLab"
TFMS = ("net10.0", "net11.0")


def utc():
    return datetime.now(timezone.utc)


def capture(*cmd):
    return subprocess.check_output(cmd, cwd=ROOT, text=True).strip()


def require_clean():
    if capture("git", "status", "--porcelain"):
        raise ValueError("Commit or move pending changes before collecting evidence")
    return capture("git", "rev-parse", "HEAD")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    source = Path(path)
    return source.read_text().strip() if source.exists() else "unavailable"


def hardware():
    cpu = next((line.split(":", 1)[1].strip() for line in read("/proc/cpuinfo").splitlines()
                if line.startswith("model name")), platform.processor())
    return dict(cpu=cpu, machine=platform.machine(), platform=platform.platform(),
                cpu_max=read("/sys/fs/cgroup/cpu.max"), memory_max=read("/sys/fs/cgroup/memory.max"))


def collect(stack, out, sequence):
    revision = require_clean()
    proof = json.loads((stack / "qualification.json").read_text())
    if (proof["revision"] != revision or proof["stack"] != STACK or
            proof["sources"] != fingerprint(stack) or not all(proof["passed"][tfm] > 0 for tfm in TFMS)):
        raise ValueError("Requalify the exact candidate before measuring")
    if out.is_relative_to(ROOT) or out.is_relative_to(stack):
        raise ValueError("Choose a fresh location outside the source trees")
    out.mkdir(parents=True)
    env = {"DOTNET_TieredCompilation": "0", "DOTNET_PROCESSOR_COUNT": "4"}
    definition = capture("git", "rev-parse", "HEAD:" + LAB)
    common = dict(experiment=EXPERIMENT, issues=[139, 11, 13, 144, 145, 148], revision=revision, dirty=False,
                  definition_git_tree=definition, integration=proof, sdk=capture("dotnet", "--version"),
                  hardware=hardware(), python=sys.version.split()[0], environment=env, mode="Release JIT",
                  protocol=LAB + "/README.md", protocol_sha256=digest(ROOT / LAB / "README.md"),
                  packages_props_sha256=digest(ROOT / "Directory.Packages.props"), runs=[])
    for source in (ROOT, stack):
        subprocess.run(["dotnet", "build", LAB, "-c", "Release", "--no-incremental"], cwd=source, check=True)

    for mode in ("ordinals", "raw", "zstd"):
        source = stack if mode == "zstd" else ROOT
        for tfm in TFMS:
            dll = f"{LAB}/bin/Release/{tfm}/{PROJECT}.dll"
            path = out / f"{mode}-{tfm}.tsv"
            command = ["dotnet", dll, mode]
            start = utc()
            run = f"{EXPERIMENT}/RUN-{start:%Y%m%d}-{sequence:03d}-{revision[:7]}-linux-x64"
            print(run, command, flush=True)
            with path.open("x") as output:
                process = subprocess.run(command, cwd=source, stdout=output, env=os.environ | env,
                                         stderr=subprocess.PIPE, text=True, check=True)
            runtime, *details = process.stderr.strip().splitlines()
            lengths = {}
            for line in details:
                suite, numbers = line.split()
                lengths[suite] = [int(item) for item in numbers.split(",")]
            if not runtime.startswith(".NET ") or not runtime.endswith(" X64"):
                raise RuntimeError(f"Unexpected runtime or diagnostics: {runtime}")
            common["runs"].append(dict(id=run, tfm=tfm, runtime=runtime, mode=mode, start=start.isoformat(),
                                       finish=utc().isoformat(), command=command, dll_sha256=digest(source / dll),
                                       frame_lengths=lengths,
                                       raw=path.name, raw_sha256=digest(path), output_equivalence="pass"))
            (out / "manifest.json").write_text(json.dumps(common, indent=2) + "\n")
            sequence += 1
    if require_clean() != revision or proof["sources"] != fingerprint(stack):
        raise RuntimeError("Source changed during collection")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stack", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--first-id", type=int, default=1)
    args = parser.parse_args()
    if platform.system() != "Linux" or platform.machine() != "x86_64" or not 1 <= args.first_id <= 994:
        parser.error("Use Linux x64 and a first RunId sequence from 1 to 994")
    collect(args.stack.resolve(), args.out.resolve(), args.first_id)
