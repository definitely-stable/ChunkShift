"""Rebuild the reduced source tree and stage applicable Core and Patching tests."""
import argparse
import io
import json
from pathlib import Path
import tempfile
import zipfile

import sequence
from compose import BEFORE_IO, blob, compose, git
from hosts import require, sha, write
from pack import snapshot

CORE = "tests/ChunkShift.Tests"
PATCH = "tests/ChunkShift.Patching.Tests"
PROGRAMS = (CORE, PATCH)
TOOLS = ("tools/reference", "tools/csm-fixtures", "tools/csp-fixtures")
SCANNER = "tools/reference/run_scanner_fuzz.py"


def scalar_probe(data):
    # The published code has no vector resolver. Keep the CPU feature and
    # positive JIT checks and require the resolver to be absent in both lanes.
    before = b'            or (f"Assembly listing for method {RESOLVER}(" in jit) != avx2):'
    after = b'            or f"Assembly listing for method {RESOLVER}(" in jit):'
    require(data.count(before) == 1, "unexpected scanner harness")
    return data.replace(before, after).replace(b'expected AVX2 hit={avx2}', b'expected scalar only')


def selected_pair(pair, product):
    require(pair["revision"] == product["base"], "wrong package revision")
    settings = product["settings"]
    require(all(pair[k] == v for k, v in settings.items()), "wrong package settings")
    require(settings["blake"] == "3.0.2" and settings["zstd"] == "0.8.8"
            and not settings["io"] and settings["clearing"] == "none"
            and settings["cleanup"] and "writer" not in settings, "unexpected package reduction")
    require(pair.get("sequential", False) == settings.get("sequential", False), "wrong verification mode")
    if "sequential" in settings:
        require(settings["sequential"] is True and settings["integrity"] and not settings["dispatch"],
                "unexpected sequential reduction")
    return settings


def prepare(pack, out):
    product = json.loads((pack / "sources.json").read_bytes())
    pair = json.loads((pack / "pair.json").read_bytes())
    options = selected_pair(pair, product)
    base = product["base"]
    require(git("rev-parse", "HEAD").decode().strip() == base, "test the exact checkout used for packaging")
    for name in ("ChunkShift", "ChunkShift.Patching"):
        archive = pack / "feed" / f'{name}.{pair["version"]}.nupkg'
        require(sha(archive) == pair["packages"][name]["sha256"], f"changed archive for {name}")

    # Recreate from the reviewed blobs. Never reuse build outputs from pack.
    out.mkdir(parents=True)
    with tempfile.TemporaryDirectory(dir=out) as temp:
        fresh = Path(temp) / "stage"
        compose(argparse.Namespace(revision=base, out=fresh, sources_only=True,
                                   dispatch=options["dispatch"], integrity=options["integrity"],
                                   sequential=options.get("sequential", False),
                                   io=False, blake3="3.0.2", buffer_return="none", writer="a"))
        require(json.loads((fresh / "sources.json").read_bytes()) == product, "source manifest mismatch")
        for path, digest in product["outputs"].items():
            require(sha(pack / "source" / path) == digest, f"source changed since pack: {path}")
        for path in (fresh / "source").iterdir():
            path.rename(out / path.name)
    require(snapshot(out) == product["outputs"], "staging copy mismatch")
    data = git("archive", "--format=zip", base, "--", "tests/.editorconfig", "tests/vectors",
               "docs/architecture/FASTCDC-GEAR-V1.txt", *PROGRAMS, *TOOLS)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        archive.extractall(out)

    # Keep the older scanner request-size assertion and, when needed, the
    # original strict verification tests. Omit only tests for absent types.
    skip = [PATCH + "/Creation/PatchTreeF2SeamTests.cs", PATCH + "/Creation/PatchEnc005PhaseATests.cs"]
    old = [CORE + "/ChunkScannerTests.cs"]
    if not options["integrity"]:
        old.extend(CORE + "/Manifest/" + name for name in
                   ("PublicArgumentContractTests.cs", "VerificationSemanticsMatrixTests.cs"))
        skip.extend(CORE + "/Manifest/" + name for name in
                    ("VerifyContentIntegrityTests.cs", "VerifyIntegrityBufferTests.cs"))
    if not options["dispatch"]:
        skip.append(CORE + "/Chunking/FastCdcAvx2Tests.cs")
        path = "src/ChunkShift/Chunking/ChunkBoundaryState.cs"
        require(blob(BEFORE_IO, path) == (out / path).read_bytes() and
                not (out / "src/ChunkShift/Chunking/FastCdcAvx2.cs").exists(), "unexpected scalar shape")
        harness = out / SCANNER
        harness.write_bytes(scalar_probe(harness.read_bytes()))
    for src in skip:
        (out / src).unlink()
    for src in old:
        (out / src).write_bytes(blob(BEFORE_IO, src))
    if options.get("sequential"):
        write(out / "sequence-tests.json", sequence.tests(out))
    projects = ["src/ChunkShift", "src/ChunkShift.Patching", *PROGRAMS]
    project_lines = [f'  <Project Path="{path}/{Path(path).name}.csproj" />' for path in projects]
    (out / "ChunkShift.slnx").write_bytes("\n".join(["<Solution>", *project_lines, "</Solution>", ""]).encode())
    write(out / "staging.json", dict(commit=base, sources=sha(pack / "sources.json"),
                                     settings=options, omitted=skip, older=old, before=BEFORE_IO,
                                     scanner=sha(out / SCANNER), files=snapshot(out)))
    print("Staged", out, "from", base, "settings", options, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pack", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    prepare(args.pack, args.out)
