#!/usr/bin/env python3
"""Replay the three CSM writer contracts from a committed tree. No timing or packaging."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile


REPO = Path(__file__).resolve().parents[3]
LAB = Path("benchmarks/experiments/core012-writer")
ENCODER = Path("src/ChunkShift/Manifest/CsmEncoderSession.cs")
INPUTS = (".editorconfig", "Directory.Build.props", "Directory.Packages.props", "README.md",
          "global.json", "src/ChunkShift", str(LAB), "tools/csm-fixtures/decode.py",
          "tools/csm-fixtures/blake3_reference.py")
ENCODERS = {
    "A": "3e6788ceb25996ada8f1a123bbdd7d677d97423ef668884b4527f0db5bff3c6b",
    "B": "93033c8ace71bec311c3c3fdaf8e2d5945bf1deca367c5f5f8acaa0aa2157880",
    "C": "fa681c173dcafd88987f4b3ecd84cb88920d833973c52c88433dbe94579cc8dd",
}
PATCHES = {
    "B": "9949ae004418e29351de59e371100de27b9ef96ee6db0545712114be997edbc5",
    "C": "406663ec6eb68620b63bb423da4bb3e17ccd0ee0b1ca658ad2584feacb11ae9c",
}


def check_sha(path, expected):
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError(f"Unexpected bytes in {path}")


def build(root, lane, framework):
    lab = root / LAB
    check_sha(root / ENCODER, ENCODERS["A"])
    if lane != "A":
        patch = lab / (lane + ".patch")
        check_sha(patch, PATCHES[lane])
        # Do not let an inherited work tree redirect the patch out of the scratch copy.
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env["GIT_CEILING_DIRECTORIES"] = str(root.parent)
        # Match the LF hashes even when the user's global Git setup checks out CRLF.
        subprocess.run(["git", "-c", "core.autocrlf=false", "-c", "core.eol=lf",
                        "apply", "--include=" + ENCODER.as_posix(), patch],
                       cwd=root, env=env, check=True)
    check_sha(root / ENCODER, ENCODERS[lane])
    project = lab / "WriterLab.csproj"
    shutil.copyfile(lab / "WriterLab.csproj.in", project)
    subprocess.run(["dotnet", "restore", project], cwd=root, check=True)
    subprocess.run(["dotnet", "build", project, "-f", framework, "-c", "Release", "--no-restore", "-m:1"],
                   cwd=root, check=True)
    return lab / "bin" / "Release" / framework / "ChunkShift.Benchmarks.dll"


def capture(root, command, path):
    with path.open("xb") as stream:
        subprocess.run(command, cwd=root, stdout=stream, check=True)
    return json.loads(path.read_bytes().splitlines()[-1])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new directory for manifests and reports")
    parser.add_argument("run_id", help="unique invocation ID")
    parser.add_argument("--framework", choices=["net8.0", "net10.0", "net11.0"], default="net10.0")
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO, text=True).strip()
    with tempfile.TemporaryDirectory(prefix="csm-writer-") as temp:
        scratch = Path(temp)
        archive = scratch / "source.zip"
        subprocess.run(["git", "archive", "--format=zip", "-o", archive, head, *INPUTS],
                       cwd=REPO, check=True)
        witness = scratch / "seq-1.bin"
        witness.write_bytes(hashlib.shake_256(b"ChunkShift-core012/0").digest(1 << 20))
        check_sha(witness, "da67605061a0dff7bfd2342c15e539e65a2cf27e73285e5153217e6438939a9f")
        cases = []
        matched = set()
        for lane in ENCODERS:
            root = scratch / lane
            with zipfile.ZipFile(archive) as source:
                source.extractall(root)
            dll = build(root, lane, args.framework)
            result = output / lane
            result.mkdir()
            cases.append(result / "check")
            for mode, params in (("inspect", []), ("check", [cases[-1]]), ("layout", []),
                                 ("matched", [witness, "create", "sha256", "1", "0"])):
                run_id = f"{args.run_id}-{args.framework}-{lane}-{mode}"
                summary = capture(root, ["dotnet", dll, mode, *params, run_id], result / (mode + ".jsonl"))
                if summary["RunId"] != run_id or not summary["Runtime"].startswith(".NET " + args.framework[3:] + "."):
                    raise ValueError(f"Unexpected runtime or RunId in {run_id}")
                if mode == "check" and summary["GrowthSuspendedWrites"] != 15:
                    raise ValueError(f"Missing growth checks in {run_id}")
                if mode == "matched":
                    if not summary["CheckedBytes"] or summary["Sessions"] != 0:
                        raise ValueError(f"Expected untimed public Create witness in {run_id}")
                    matched.add((summary["Sha256"], summary["ManifestId"], summary["FileDigest"]))
        if len(matched) != 1:
            raise ValueError("Public Create witness mismatch")
        tools = scratch / "A" / LAB
        compare = capture(scratch, [sys.executable, "-B", tools / "compare.py", *cases], output / "compare.jsonl")
        layout = capture(scratch, [sys.executable, "-B", tools / "check-capacity.py",
                                   *(path.parent for path in cases)], output / "capacity.json")
        # Independently recorded from every occupancy in evidence 550.
        if layout["BlockBytesSha256"] != "6B040629D4A656B7FC170A93FDDD50A758D0ACAE43C8668C5C738BB9DD43B8EF":
            raise ValueError("CBLK layout differs from the original A control")
        report = {"revision": head, "framework": args.framework, "encoders": ENCODERS,
                  "comparison": compare, "capacity": layout, "createSha256": next(iter(matched))[0]}
        (output / "qualification.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report))


if __name__ == "__main__":
    main()
