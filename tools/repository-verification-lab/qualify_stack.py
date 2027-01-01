"""Compile the #139 reader against pinned #645 sources without changing either checkout."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tarfile
import tempfile
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[2]
FIFO = "868dd108d8694c3646c4b7da20fcde4bc72fbbcf"
STACK = "46796dede33b4ffef11fbf0d446392343696e494"
REPO = "src/ChunkShift.Repository"
TESTS = "tests/ChunkShift.Repository.Tests"
LAB = "tools/repository-verification-lab"


def expected_stack(revision):
    # The squash of #645 has the identical tree but a different commit id.
    # Historical measurements must still prove the exact original dependency.
    if revision in {
        "0eb45d964805611473a88babd2ee3c8bf0341e34",
        "a4d0570b5a0b2f73af57d397b3a766fe26886661",
        "57c5dba9b0bdd83a0b77fd2df49e4dda381d7e4f",
        "53e18be803be5c998724b2b6b47efd346f2bbaca",
    }:
        return "b86e4db1c94929af7c6c977b1b57a65621d11623"
    return STACK


def extract(revision, paths, destination):
    with tempfile.TemporaryFile() as archive:
        subprocess.run(["git", "archive", "--format=tar", revision, "--", *paths],
                       cwd=ROOT, stdout=archive, check=True)
        archive.seek(0)
        with tarfile.open(fileobj=archive) as source:
            source.extractall(destination, filter="data")


def fingerprint(root):
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if {"obj", "bin", "results"}.intersection(relative.parts) or not path.is_file():
            continue
        if relative.as_posix() != "qualification.json":
            digest.update(relative.as_posix().encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def add_reference(out):
    """Compile the previous reader inside the lab, never inside the product."""
    for name in ("VerifiedPackSession.cs", "CatalogPackSession.cs"):
        contents = subprocess.check_output(
            ["git", "--no-replace-objects", "show", f"{FIFO}:{REPO}/Verification/{name}"], cwd=ROOT, text=True)
        marker = "namespace ChunkShift.Repository;"
        if contents.count(marker) != 1:
            raise ValueError(f"Unexpected reference namespace in {name}")
        path = out / LAB / ("Reference" + name)
        path.write_text(contents.replace(marker, "namespace ChunkShift.Repository.VerificationLab.Reference;"))


def add_item(project, item):
    text = project.read_text()
    if text.count("</Project>") != 1:
        raise ValueError(f"Unexpected project file: {project}")
    project.write_text(text.replace("</Project>", f"  <ItemGroup>{item}</ItemGroup>\n</Project>"))


def qualify(out, *, tests_only=False):
    if out.is_relative_to(ROOT):
        raise ValueError("Use a new directory outside the checkout")
    out.mkdir(parents=True)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    print("Candidate", revision, "Fixed24 and direct A", STACK, flush=True)
    extract(revision, ["Directory.Build.props", "Directory.Packages.props", "global.json", "README.md",
                       ".editorconfig", "src/ChunkShift", REPO, TESTS, LAB], out)
    # Compile both test suites together. Importing only the production sources
    # would hide name collisions with the #645 test namespaces.
    vectors = "tools/repository-pack-lab/v1-vectors/vectors.json"
    paths = [REPO + "/LocalObjectFile.cs", vectors]
    paths += [base + "/" + name for base in (REPO, TESTS) for name in ("Catalogs", "Packs", "Indexes")]
    for path in paths:
        if (out / path).exists():
            raise ValueError(f"{path} already present, run the integrated tests directly")
    extract(STACK, paths, out)
    add_item(out / TESTS / "ChunkShift.Repository.Tests.csproj",
             f'<EmbeddedResource Include="../../{vectors}" LogicalName="PackV1Vectors.json" />')
    project = out / REPO / "ChunkShift.Repository.csproj"
    if 'Include="ZstdSharp.Port"' not in project.read_text():
        # Same central package version and dependency as #645, isolated copy only.
        add_item(project, '<PackageReference Include="ZstdSharp.Port" />')
    if not tests_only:
        add_reference(out)
    counts = {}
    sources = fingerprint(out)
    for tfm in ("net10.0", "net11.0"):
        subprocess.run(["dotnet", "test", TESTS, "-f", tfm, "-c", "Release",
                        "--logger", f"trx;LogFileName={tfm}.trx", "--results-directory", str(out / "results")],
                       cwd=out, check=True)
        results = ElementTree.parse(out / "results" / f"{tfm}.trx")
        tests = results.findall(".//{*}UnitTestResult")
        names = [t.get("testName", "") for t in tests]
        expected = ("CatalogPackSessionTests.PublishedSnapshot", "CatalogPackSessionTests.VerifiedRange", "VerifiedPackSessionTests.",
                    "VerifiedRangeTests.", "HttpRangeSourceTests.", "Tests.Catalogs.",
                    "Tests.Packs.PackVectorTests.", "Tests.Indexes.")
        if (not all(any(case in name for name in names) for case in expected) or
                not all(t.get("outcome") == "Passed" for t in tests)):
            raise RuntimeError(f"Missing or incomplete integration checks for {tfm}")
        counts[tfm] = len(tests)
    if sources != fingerprint(out):
        raise RuntimeError("Integration sources changed during qualification")
    if tests_only:
        return  # A CI build without the legacy FIFO reader cannot qualify a benchmark.
    record = dict(revision=revision, stack=STACK, fifo=FIFO, sources=sources, passed=counts)
    (out / "qualification.json").write_text(json.dumps(record, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--tests-only", action="store_true", help="Run all tests without preparing a benchmark")
    args = parser.parse_args()
    qualify(args.directory.resolve(), tests_only=args.tests_only)
