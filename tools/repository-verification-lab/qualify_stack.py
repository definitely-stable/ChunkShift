"""Compile the #139 reader against pinned #645 sources without changing either checkout."""

import argparse
import hashlib
from pathlib import Path
import subprocess
import tarfile
import tempfile
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[2]
STACK = "b86e4db1c94929af7c6c977b1b57a65621d11623"
REPO = "src/ChunkShift.Repository"
TESTS = "tests/ChunkShift.Repository.Tests"
LAB = "tools/repository-verification-lab"


def extract(revision, paths, destination):
    with tempfile.TemporaryFile() as archive:
        subprocess.run(["git", "archive", "--format=tar", revision, "--", *paths],
                       cwd=ROOT, stdout=archive, check=True)
        archive.seek(0)
        with tarfile.open(fileobj=archive) as source:
            source.extractall(destination, filter="data")


def qualify(out):
    if out.is_relative_to(ROOT):
        raise ValueError("Use a new directory outside the checkout")
    out.mkdir(parents=True)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    print("Candidate", revision, "Fixed24 and direct A", STACK, flush=True)
    extract(revision, ["Directory.Build.props", "Directory.Packages.props", "global.json", "README.md",
                       ".editorconfig", "src/ChunkShift", REPO, TESTS, LAB], out)
    # No merge or checkout. Import only the missing internal dependency sources.
    for name in ("Catalogs", "Packs", "Indexes", "LocalObjectFile.cs"):
        if (out / REPO / name).exists():
            raise ValueError(f"{name} already present, run the integrated tests directly")
    extract(STACK, [REPO + "/" + name for name in ("Catalogs", "Packs", "Indexes", "LocalObjectFile.cs")], out)
    project = out / REPO / "ChunkShift.Repository.csproj"
    text = project.read_text()
    if 'Include="ZstdSharp.Port"' not in text:
        # Same central package version and dependency as #645, isolated copy only.
        text = text.replace("</Project>", '  <ItemGroup><PackageReference Include="ZstdSharp.Port" /></ItemGroup>\n</Project>')
        project.write_text(text)
    for path in sorted((out / REPO).rglob("*.cs")):
        print(hashlib.sha256(path.read_bytes()).hexdigest(), path.relative_to(out))
    for tfm in ("net10.0", "net11.0"):
        subprocess.run(["dotnet", "test", TESTS, "-f", tfm, "-c", "Release",
                        "--filter", "FullyQualifiedName~CatalogPackSessionTests",
                        "--logger", f"trx;LogFileName={tfm}.trx", "--results-directory", str(out / "results")],
                       cwd=out, check=True)
        results = ElementTree.parse(out / "results" / f"{tfm}.trx")
        tests = results.findall(".//{*}UnitTestResult")
        if not tests or not all(t.get("outcome") == "Passed" for t in tests):
            raise RuntimeError(f"Missing or incomplete integration checks for {tfm}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    qualify(parser.parse_args().directory.resolve())
