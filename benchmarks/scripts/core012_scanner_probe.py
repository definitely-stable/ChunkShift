#!/usr/bin/env python3
"""Exercise scanner I/O accounting, terminal cleanup and simultaneously active leases.

Run from the repository root. Builds instrumented copies of the Core sources,
never timed binaries or packages. E.g. python3 benchmarks/scripts/core012_scanner_probe.py
--output artifacts/scanner-probe [--source /path/to/offline-feed].
"""
import argparse
import hashlib
import itertools
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

import core012_scanner_variants as variants

PROBE = Path(__file__).with_suffix(".cs")
TFMS = ("net8.0", "net10.0")
PROJECT = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <TargetFrameworks>net8.0;net10.0</TargetFrameworks>
    <OutputType>Exe</OutputType>
    <IsPackable>false</IsPackable>
    <GenerateDocumentationFile>false</GenerateDocumentationFile>
  </PropertyGroup>
  <ItemGroup>
    <PackageReference Include="Blake3" />
  </ItemGroup>
</Project>
"""


def run(root, output, source, smoke):
    # Compile a private diagnostic executable from the exact scanner sources
    # rather than changing the package project or adding an API for test pools.
    for name in ("global.json", "Directory.Build.props", "Directory.Packages.props", ".editorconfig"):
        shutil.copyfile(name, root / name)
    shutil.copytree("src/ChunkShift", root / "src/ChunkShift", ignore=shutil.ignore_patterns("bin", "obj"))
    shutil.copyfile(PROBE, root / "ScannerProbe.cs")
    (root / "Probe.csproj").write_text(PROJECT, encoding="utf-8")
    options = ["-m:1", "-nr:false", "--disable-build-servers"]
    feed = ["--source", str(source.resolve())] if source else []
    subprocess.run(["dotnet", "restore", "Probe.csproj", *options, *feed], cwd=root, check=True)

    controls = {}
    environments = {}
    source_digest = None
    matrix = itertools.product(variants.IOS, variants.CUTS, variants.CLEARS)
    for io, cut, clear in ([("new", "auto", "touched")] if smoke else matrix):
        label = f"{io}-{cut}-{clear}"
        print(label, flush=True)
        for path in variants.ORIGINAL:
            shutil.copyfile(path, root / path)
        info = variants.generate(root, io, cut, clear)
        kernel = root / variants.KERNEL
        text = kernel.read_text(encoding="utf-8")
        if text.count("ArrayPool<byte>.Shared.") != 2:
            raise ValueError("unexpected pool call sites")
        text = text.replace("ArrayPool<byte>.Shared.", "ScannerProbe.Shared.")
        kernel.write_bytes(text.encode("utf-8"))
        info["instrumentedKernelSha256"] = variants.sha(text)
        info["probeSha256"] = hashlib.sha256(PROBE.read_bytes()).hexdigest()
        (output / f"{label}.json").write_text(json.dumps(info, indent=2) + "\n", encoding="utf-8")
        subprocess.run(["dotnet", "build", "Probe.csproj", "-c", "Release", "--no-restore", *options],
                       cwd=root, check=True)
        for tfm in TFMS:
            dll = root / "bin/Release" / tfm / "Probe.dll"
            result = subprocess.check_output(["dotnet", dll, clear], cwd=root)
            (output / f"{label}-{tfm}.json").write_bytes(result)
            data = json.loads(result)
            read_size = 65536 if io == "old" else 262144
            if (data["readSize"] != read_size or data["policy"] != clear or len(data["cases"]) != 24
                    or [r["scans"] for r in data["saturation"]] != [1, 4, 16, 64]):
                raise ValueError(f"{label} {tfm}: incomplete probe")
            for row in data["saturation"]:
                if row["requested"] != 4 * read_size * row["scans"] or row["rented"] < row["requested"]:
                    raise ValueError(f"{label} {tfm}: unexpected simultaneous capacity")
            # With an identical I/O topology the cut dispatch and return
            # policy must not affect the read/copy and ownership accounts.
            facts = [{k: val for k, val in row.items() if k != "cleared"} for row in data["cases"]]
            if facts != controls.setdefault(io, facts):
                raise ValueError(f"{label} {tfm}: scanner diagnostic mismatch")
            if source_digest is None:
                source_digest = data["dataSha256"]
            host = {key: data[key] for key in ("arch", "runtime", "avx2", "blake3")}
            if source_digest != data["dataSha256"] or host != environments.setdefault(tfm, host):
                raise ValueError(f"{label} {tfm}: source, ISA or environment drift")
    print("Probe PASS. No timing data collected.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source", type=Path, help="optional local NuGet feed")
    parser.add_argument("--smoke", action="store_true", help="new/auto/touched on both TFMs")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="core012-scanner-") as directory:
        run(Path(directory), args.output, args.source, args.smoke)
