"""Collect the frozen window and range experiments with a qualified source overlay."""

import argparse
import gzip
import json
import os
from pathlib import Path
import platform
import subprocess
import sys

import audit_ranges
import audit_restore
from collect import PROJECT, TFMS, capture, digest, hardware, require_clean, utc
from qualify_stack import FIFO, LAB, ROOT, STACK, fingerprint
from restore_corpus import FILES_SHA256

LOCAL = "REPO-VERIFY-002"
REMOTE = "REPO-REMOTE-002"
DATASETS = ("raw", "zstd", "managed-p0", "managed", "source")
ENVIRONMENT = {"DOTNET_TieredCompilation": "0", "DOTNET_PROCESSOR_COUNT": "4"}


def freeze(path):
    compressed = path.with_suffix(".tsv.gz")
    with compressed.open("xb") as target:
        target.write(gzip.compress(path.read_bytes(), compresslevel=9, mtime=0))
    hashes = {"file": compressed.name, "sha256": digest(compressed), "tsv_sha256": digest(path)}
    path.unlink()
    return hashes


def collect(stack, corpus, out, local_id, remote_id, followup):
    revision = require_clean()
    proof = json.loads((stack / "qualification.json").read_text())
    if (proof["revision"] != revision or proof["stack"] != STACK or proof["fifo"] != FIFO or
            proof["sources"] != fingerprint(stack) or not all(proof["passed"][tfm] > 0 for tfm in TFMS)):
        raise ValueError("Requalify the exact candidate before measuring")
    if any(out.is_relative_to(path) for path in (ROOT, stack, corpus)):
        raise ValueError("Use a new directory outside the sources and corpus")
    out.mkdir(parents=True)
    for name, expected in FILES_SHA256.items():
        if digest(corpus / name / "files.tsv") != expected:
            raise ValueError(f"Unrecognized corpus {name}")
    subprocess.run(["dotnet", "build", LAB, "-c", "Release", "--no-incremental"], cwd=stack, check=True)
    if require_clean() != revision or proof["sources"] != fingerprint(stack):
        raise RuntimeError("Source changed during build")
    protocol = LAB + "/RESTORE.md"
    common = dict(revision=revision, dirty=False, integration=proof, sdk=capture("dotnet", "--version"),
                  hardware=hardware(), python=sys.version.split()[0], environment=ENVIRONMENT, mode="Release JIT",
                  definition_git_tree=capture("git", "rev-parse", "HEAD:" + LAB),
                  protocol=protocol, protocol_sha256=digest(ROOT / protocol),
                  packages_props_sha256=digest(ROOT / "Directory.Packages.props"))
    datasets = ("zstd",) if followup else DATASETS
    for experiment, sequence in ((LOCAL, local_id), (REMOTE, remote_id)):
        if followup and experiment == REMOTE:
            break
        target = out / experiment
        local = experiment == LOCAL
        manifest = dict(**common, experiment=experiment, issues=[139, 11, 13, 144, 145, 148] if local else [148, 139, 13],
                        runs=[])
        if local:
            manifest["histories"] = {name: dict(files_sha256=expected, provenance_sha256=digest(
                corpus / name / "provenance.json")) for name, expected in FILES_SHA256.items()}
        for name in datasets if local else ("ranges",):
            for tfm in TFMS:
                folder = target / tfm
                folder.mkdir(parents=True, exist_ok=True)
                dll = f"{LAB}/bin/Release/{tfm}/{PROJECT}.dll"
                path = folder / f"{name}.tsv"
                trace = folder / f"{name}.trace.tsv"
                command = ["dotnet", dll] + (["restore", name, "$corpus", "$trace"] if local else ["ranges"])
                start = utc()
                run_id = f"{experiment}/RUN-{start:%Y%m%d}-{sequence:03d}-{revision[:7]}-linux-x64"
                print(start.isoformat(), run_id, command, flush=True)
                substitutions = {"$corpus": str(corpus), "$trace": str(trace)}
                with path.open("xb") as output:
                    run = subprocess.run([substitutions.get(arg, arg) for arg in command], cwd=stack,
                                         env=os.environ | ENVIRONMENT, stdout=output, stderr=subprocess.PIPE)
                finish = utc()
                if run.returncode:
                    print(run.stderr.decode(), file=sys.stderr)
                    run.check_returncode()
                runtime, *details = run.stderr.decode().strip().splitlines()
                if not runtime.startswith(".NET " + tfm[3:] + ".") or not runtime.endswith(" X64"):
                    raise RuntimeError(f"Runtime mismatch: {runtime}")
                corpus_id = (audit_restore.FIXTURES[name.removesuffix("-p0")][0] if local else audit_ranges.CORPUS)
                record = dict(id=run_id, tfm=tfm, runtime=runtime, dataset=name, start=start.isoformat(),
                              finish=finish.isoformat(), command=command, dll_sha256=digest(stack / dll),
                              corpus=corpus_id, details=details, warmups=1, samples=6 if local else 7,
                              raw=freeze(path), output_equivalence="pass")
                if local:
                    record["trace"] = freeze(trace)
                manifest["runs"].append(record)
                (target / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
                sequence += 1
        if local:
            audit_restore.audit(target, datasets)
        else:
            audit_ranges.audit(target)
    if require_clean() != revision or proof["sources"] != fingerprint(stack):
        raise RuntimeError("Source changed during measurement")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stack", type=Path)
    parser.add_argument("corpus", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--local-id", type=int, default=13)
    parser.add_argument("--remote-id", type=int, default=1)
    parser.add_argument("--zstd-followup", action="store_true")
    args = parser.parse_args()
    if (platform.system() != "Linux" or platform.machine() != "x86_64" or
            not 1 <= args.local_id <= 990 or not 1 <= args.remote_id <= 998):
        parser.error("Use Linux x64 and a valid initial sequence for each experiment")
    collect(args.stack.resolve(), args.corpus.resolve(), args.out.resolve(), args.local_id, args.remote_id, args.zstd_followup)
