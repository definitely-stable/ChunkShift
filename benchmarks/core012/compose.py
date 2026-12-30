"""Rehearse a reduced package pair from pinned engineering blobs, outside Git.

No publication checkout, PR or version-file edits are involved. Keep the 0.1.1
dependency floors. Drop lab-only encoder hooks and retain the #474 ownership
fixes. The qualifying comparison is against the actual signed packages.
"""
import argparse
import json
from pathlib import Path
import re
import subprocess

import hygiene
import sequence
from pack import REPO, apply_writer, archive, build, delta, pin_packages, snapshot, variants, write

BEFORE_IO = "4bdcad92384726c897e9f0140938ad94fa99d983"
BEFORE_LAB = "5372678ae8451a71cc95eb24f30855cbbd7e0633"
HARDENED = "da1ea6f1277ec420896241478841b79bf6d660f3"
TREES = {
    "src/ChunkShift": "fcc92e82ed857d5db24323fc5228295d63ba3b72",
    "src/ChunkShift.Patching": "de8ccde46482b7fbe86971af15cec80dde93256a",
}
CORE = "src/ChunkShift/"
PATCH = "src/ChunkShift.Patching/"
CREATE = PATCH + "Creation/"
INTEGRITY = ("ChunkManifest.cs", "ManifestVerificationResult.cs",
             "Manifest/CsmContentVerifier.cs", "Manifest/CsmReader.cs")
DISPATCH = ("Chunking/ChunkBoundaryState.cs", "Chunking/FastCdcGearTable.cs")
ENCODER = ("CspCreateExecution.cs", "CspEncoderPolicy.cs", "CspPatchBuilder.cs",
           "CspPatchBuilder.Pipeline.cs")
LAB = ("CspBuildStageProbe.cs", "CspCandidateSelection.cs", "CspCandidateTrace.cs",
       "ICspResearchCandidateSelector.cs")


def git(*args):
    return subprocess.check_output(["git", *args], cwd=REPO)


def blob(rev, path):
    return git("show", rev + ":" + path)


def remove_benchmark_access(project):
    # The published assemblies grant internal access only to their own
    # tests. A rehearsal must not depend on the benchmarking assembly.
    line = b'    <InternalsVisibleTo Include="ChunkShift.Benchmarks" />\n'
    if project.count(line) != 1 or project.count(b"ChunkShift.Benchmarks") != 1:
        raise ValueError("unexpected benchmark access declaration")
    return project.replace(line, b"")


def historical_pipeline():
    # The pre-probe file defaults to two workers and has the old window
    # handoff. Retain the exact source of the later rent-before-release fix.
    path = CREATE + "CspPatchBuilder.Pipeline.cs"
    base = blob(BEFORE_LAB, path)
    since = blob(HARDENED + "^", path)
    changed = blob(HARDENED, path)
    end = b"                choice.Stored.CopyTo(stored);"

    def block(source, begin):
        i = source.index(begin)
        return source[i:source.index(end, i)]
    old = block(since, b"            item.BaseWindow?.Dispose();")
    new = block(changed, b"            // The raw form is the target bytes themselves:")
    if base.count(old) != 1 or since.replace(old, new) != changed:
        raise ValueError("unrecognized pipeline delta")
    return base.replace(old, new)


def reduce(root, integrity, *, keep_io=False, keep_dispatch=False):
    for folder in (CORE, PATCH):
        project = root / folder / (Path(folder).name + ".csproj")
        project.write_bytes(remove_benchmark_access(project.read_bytes()))
    if not keep_io:
        (root / variants.KERNEL).write_bytes(blob(BEFORE_IO, variants.KERNEL.as_posix()))
    if not keep_dispatch:
        for name in DISPATCH:
            (root / (CORE + name)).write_bytes(blob(BEFORE_IO, CORE + name))
        (root / (CORE + "Chunking/FastCdcAvx2.cs")).unlink()
    if not integrity:
        for name in INTEGRITY:
            (root / (CORE + name)).write_bytes(blob(BEFORE_IO, CORE + name))
        (root / (CORE + "Manifest/CsmIntegrityVerifier.cs")).unlink()
        pending = root / (CORE + "PublicAPI.Unshipped.txt")
        lines = pending.read_bytes().splitlines(keepends=True)
        if len(lines) != 3 or b"ContentBoundariesVerified" not in lines[1] or b"VerifyContentIntegrityAsync" not in lines[2]:
            raise ValueError("unexpected pending API entries")
        pending.write_bytes(lines[0])
    for name in LAB:
        (root / (CREATE + name)).unlink()
    for name in ENCODER:
        data = historical_pipeline() if name.endswith(".Pipeline.cs") else blob(BEFORE_LAB, CREATE + name)
        path = root / (CREATE + name)
        if name == "CspPatchBuilder.cs":
            # The pre-probe file also predates the three internal test seams
            # present in both 0.1.1 and the current builder. Retain their
            # visibility without pulling in the research selector or tracing.
            reviewed = path.read_bytes()
            for declaration in (b"static bool TryMeasureCandidate(",
                                b"static List<int> FindCandidateStarts(",
                                b"readonly record struct BaseRecord("):
                old, current = b"private " + declaration, b"internal " + declaration
                if data.count(old) != 1 or reviewed.count(current) != 1:
                    raise ValueError(f"unrecognized candidate helper: {declaration!r}")
                data = data.replace(old, current)
        path.write_bytes(data)
    # Keep the published limit diagnostics, including the specification name.
    for name, count in (("ChunkPatch.cs", 2), ("Application/CspApplier.cs", 2),
                        ("Creation/CspPatchBuilder.cs", 3)):
        path = root / (PATCH + name)
        text = path.read_bytes()
        if text.count(b"CSP-V1-CANDIDATE section 8") != count:
            raise ValueError(f"diagnostic text drift in {name}")
        path.write_bytes(text.replace(b"CSP-V1-CANDIDATE section 8", b"CSP-V1 section 8"))


def compose(args):
    base = git("rev-parse", "--verify", args.revision + "^{commit}").decode().strip()
    for name, expected in TREES.items():
        if git("rev-parse", f"{base}:{name}").decode().strip() != expected:
            raise ValueError(f"unreviewed product tree at {base}: {name}")
    root = args.out / "source"
    args.out.mkdir(parents=True)
    archive(root, base)
    original = snapshot(root)
    reduce(root, args.integrity, keep_io=args.io, keep_dispatch=args.dispatch)
    pin_packages(root, args.blake3)
    if args.buffer_return != "none":
        prior = snapshot(root)
        hygiene.apply(root, args.buffer_return)
        changes = delta(prior, snapshot(root))
        if set(changes) != {hygiene.VERIFIER.as_posix(), variants.KERNEL.as_posix()}:
            raise ValueError("unexpected clearing scope")
        write(args.out / "clearing.json", dict(changes=changes, policy=args.buffer_return))
    settings = dict(integrity=args.integrity, io=args.io, dispatch=args.dispatch,
                    blake=args.blake3, zstd="0.8.8", cleanup=True, clearing=args.buffer_return)
    if args.sequential:
        if not args.integrity or args.io or args.dispatch or args.blake3 != "3.0.2" or (
                args.buffer_return != "none" or args.writer != "a"):
            raise ValueError("the sequential comparison requires the unmodified integrity controls")
        write(args.out / "sequence.json", sequence.product(root))
        settings["sequential"] = True
    if args.writer != "a":
        patch = REPO / "benchmarks/experiments/core012-writer" / (args.writer.upper() + ".patch")
        write(args.out / "writer.json", apply_writer(root, patch, args.writer))
        settings["writer"] = args.writer
    current = snapshot(root)
    write(args.out / "sources.json", {"base": base, "inputs": original, "settings": settings,
                                      "changes": delta(original, current), "outputs": current})
    if args.sources_only:
        return
    version = f"0.1.2-local.g{base[:8]}.{args.batch}"
    build(args.out, args.feed, version, base, args.blake3, root)
    pair = args.out / "pair.json"
    write(pair, {**json.loads(pair.read_bytes()), **settings})
    print(version, pair)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--feed", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--batch", required=True)
    parser.add_argument("--integrity", action="store_true")
    parser.add_argument("--sequential", action="store_true",
                        help="only with --integrity, test sequential verification on all streams")
    parser.add_argument("--io", action="store_true")
    parser.add_argument("--dispatch", action="store_true")
    parser.add_argument("--blake3", choices=("3.0.2", "3.1.0"), default="3.0.2")
    parser.add_argument("--buffer-return", choices=variants.CLEARS, default="none",
                        help="raw buffer diagnostics, never selected by the qualification workflow")
    parser.add_argument("--writer", choices=("a", "b", "c"), default="a",
                        help="B/C are isolated comparison arms, never a production selection")
    parser.add_argument("--sources-only", action="store_true")
    args = parser.parse_args()
    args.out, args.feed = args.out.resolve(), args.feed.resolve(strict=True)
    if not re.fullmatch("[a-z][a-z0-9]{0,20}", args.batch):
        parser.error("invalid batch")
    if args.buffer_return != "none" and (not args.integrity or args.io or args.dispatch or args.blake3 != "3.0.2"):
        parser.error("clearing needs the integrity API, original scalar scanner and Blake3 3.0.2")
    if args.writer != "a" and (args.integrity or args.io or args.dispatch or args.blake3 != "3.0.2"):
        parser.error("writer comparisons require the cleanup-only package")
    compose(args)
