"""Isolated package builds for the factorial and verification screens.

Only archived product files are changed. Never restore, edit or pack a developer's
project in place. All package graphs use the 0.1.1 validation baseline and zstd.
"""
import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import zipfile

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "benchmarks/scripts"))
import core012_scanner_variants as variants

# I/O, dispatch, pooling, managed hashing. Hash-only pair = h0 vs os.
LANES = {
    "h0": ("old", "scalar", "none", "3.0.2"),
    "os": ("old", "scalar", "none", "3.1.0"),
    "oa": ("old", "auto", "none", "3.1.0"),
    "ns": ("new", "scalar", "none", "3.1.0"),
    "na": ("new", "auto", "none", "3.1.0"),
    "w1": ("new", "auto", "none", "3.1.0"),
    "w2": ("new", "auto", "none", "3.1.0"),
    "full": ("new", "auto", "full", "3.1.0"),
    "touched": ("new", "auto", "touched", "3.1.0"),
    "b": ("new", "auto", "none", "3.1.0"),
    "c": ("new", "auto", "none", "3.1.0"),
}
PRODUCT = ["src/ChunkShift", "src/ChunkShift.Patching"]
ROOTS = [*PRODUCT, ".editorconfig", "Directory.Build.props", "Directory.Packages.props",
         "global.json", "README.md", "LICENSE"]
WRITER = "src/ChunkShift/Manifest/CsmEncoderSession.cs"
ENCODERS = {
    "a": "3e6788ceb25996ada8f1a123bbdd7d677d97423ef668884b4527f0db5bff3c6b",
    "b": "93033c8ace71bec311c3c3fdaf8e2d5945bf1deca367c5f5f8acaa0aa2157880",
    "c": "fa681c173dcafd88987f4b3ecd84cb88920d833973c52c88433dbe94579cc8dd",
}
PATCHES = {
    "b": "9949ae004418e29351de59e371100de27b9ef96ee6db0545712114be997edbc5",
    "c": "406663ec6eb68620b63bb423da4bb3e17ccd0ee0b1ca658ad2584feacb11ae9c",
}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, data):
    path.write_text(json.dumps(data, sort_keys=True, indent=2) + "\n", encoding="utf-8", newline="\n")


def archive(destination, revision):
    data = subprocess.check_output(["git", "archive", "--format=zip", revision, "--", *ROOTS], cwd=REPO)
    with zipfile.ZipFile(io.BytesIO(data)) as zipped:
        zipped.extractall(destination)


def pin_packages(root, blake):
    central = root / "Directory.Packages.props"
    text = central.read_text(encoding="utf-8")
    for package, original, new in (("Blake3", "3.1.0", blake), ("ZstdSharp.Port", "0.9.1", "0.8.8")):
        text = variants.replace_once(text, f'Include="{package}" Version="{original}"',
                                    f'Include="{package}" Version="{new}"')
    central.write_bytes(text.encode("utf-8"))


def snapshot(root):
    return {path.relative_to(root).as_posix(): sha(path)
            for path in sorted(root.rglob("*")) if path.is_file()}


def delta(first, last):
    return {name: [first.get(name), last.get(name)]
            for name in sorted(set(first) | set(last)) if first.get(name) != last.get(name)}


def apply_reviewed(root, patch, expected_digest, expected_changes):
    """Apply one reviewed diff in a fresh source copy and verify its entire footprint."""
    if root.resolve() == REPO or (root / ".git").exists():
        raise ValueError("use a disposable tree outside the checkout")
    data = patch.read_bytes()
    fingerprint = hashlib.sha256(data).hexdigest()
    if fingerprint != expected_digest or any(sha(root / p) != old for p, (old, _) in expected_changes.items()):
        raise ValueError(f"unrecognized input or patch: {patch.name}")
    before = snapshot(root)
    # The disposable archive has no checkout attributes. Pin its LF bytes
    # for both the dry check and the write, independent of Git for Windows.
    command = ["git", "-c", "core.autocrlf=false", "-c", "core.eol=lf", "apply", "--whitespace=error"]
    for options in (["--check"], []):
        subprocess.run([*command, *options, "-"], cwd=root, input=data, check=True)
    changed = delta(before, snapshot(root))
    if changed != expected_changes:
        raise ValueError(f"unapproved change in {patch.name}: {list(changed)}")
    return {"patch": fingerprint, "changes": changed}


def apply_writer(root, patch, lane):
    if lane not in PATCHES:
        raise ValueError("unrecognized writer lane")
    return apply_reviewed(root, patch, PATCHES[lane], {WRITER: [ENCODERS["a"], ENCODERS[lane]]})


def build(work, feed, version, base, blake, source):
    def run(*cmd):
        with (work / "build.log").open("a", encoding="utf-8") as log:
            print(*cmd, file=log, flush=True)
            subprocess.run(cmd, check=True, stdout=log, stderr=subprocess.STDOUT, cwd=source)

    props = ["-m:1", "--disable-build-servers", f"-p:Version={version}",
             f"-p:PackageVersion={version}", "-p:PackageValidationBaselineVersion=0.1.1",
             "-p:EnableSourceLink=false", "-p:EnableSourceControlManagerQueries=false",
             f"-p:SourceRevisionId={base}"]
    project = "src/ChunkShift.Patching/ChunkShift.Patching.csproj"
    from hosts import packages as client
    cache = work / "nuget"
    run("dotnet", "restore", project, "--source", feed, "--configfile", client.CONFIG,
        "--packages", cache, "--no-http-cache", *props)
    for folder in PRODUCT:
        assets = json.loads((source / folder / "obj/project.assets.json").read_bytes())
        client.check_restore(assets, cache)
        write(work / (Path(folder).name + "-restore.json"), assets)
    run("dotnet", "build", "src/ChunkShift/ChunkShift.csproj", "-c", "Release", "--no-restore", *props)
    run("dotnet", "build", project, "-c", "Release", "--no-restore", *props)
    packages = {}
    for folder in PRODUCT:
        name = Path(folder).name
        run("dotnet", "pack", f"{folder}/{name}.csproj", "-c", "Release", "--no-build",
            "--no-restore", "-o", work / "feed", *props)
        nupkg = work / f"feed/{name}.{version}.nupkg"
        run(sys.executable, REPO / "tools/package/check_dependencies.py", nupkg,
            "--packages-props", source / "Directory.Packages.props")
        with zipfile.ZipFile(nupkg) as archive_file:
            files = {f.filename: {"bytes": f.file_size,
                                   "sha256": hashlib.sha256(archive_file.read(f)).hexdigest()}
                     for f in archive_file.infolist() if f.filename.endswith(".dll")}
        packages[name] = {"sha256": sha(nupkg), "bytes": nupkg.stat().st_size, "assemblies": files}
    write(work / "pair.json", {"revision": base, "version": version, "blake": blake,
                               "zstd": "0.8.8", "packages": packages})


def prepare(args, lane):
    out = args.out / lane
    out.mkdir(parents=True)
    root = out / "source"
    base = subprocess.check_output(["git", "rev-parse", "--verify", args.revision + "^{commit}"],
                                   text=True, cwd=REPO).strip()
    version = f"0.1.2-lab.g{base[:8]}.{args.batch}.{lane}"
    archive(root, base)
    first = snapshot(root)
    io_size, cut, clear, blake = LANES[lane]
    scanner = variants.generate(root, io_size, cut, clear)
    write(out / "scanner.json", scanner)
    pin_packages(root, blake)
    if lane in ("w1", "w2"):
        verifier = root / "src/ChunkShift/Manifest/CsmIntegrityVerifier.cs"
        if sha(verifier) not in {
            # First resource study, then the linked-callback correction.
            "57f33faae13e8f4112358aa95a53ed059e52a55098ab9333d42ee6af48dac190",
            "56bdc639dd51bda9c9c9c432ab87677e15d974440e0bf2b11e52027873df883b",
        }:
            raise ValueError("unrecognized integration path")
        code = variants.replace_once(verifier.read_text(encoding="utf-8"),
                                     "const int MaxParallelWorkers = 4;",
                                     f"const int MaxParallelWorkers = {lane[1]};")
        verifier.write_bytes(code.encode("utf-8"))
    if lane in ("b", "c"):
        patch = args.writer_patches / (lane.upper() + ".patch")
        write(out / "writer.json", apply_writer(root, patch, lane))
    final = snapshot(root)
    write(out / "sources.json", {"base": base, "variant": lane, "inputs": first,
                                  "changes": delta(first, final), "outputs": final})
    print(lane, version, flush=True)
    build(out, args.feed, version, base, blake, root)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--batch", required=True, help="unique alphabetic prefix + digits")
    parser.add_argument("--feed", type=Path, required=True)
    parser.add_argument("--writer-patches", type=Path)
    parser.add_argument("lanes", nargs="+", choices=LANES)
    args = parser.parse_args()
    args.out, args.feed = args.out.resolve(), args.feed.resolve(strict=True)
    if not re.fullmatch("[a-z][a-z0-9]{0,20}", args.batch):
        parser.error("invalid batch")
    if set(args.lanes).intersection(("b", "c")):
        if not args.writer_patches:
            parser.error("supply the reviewed writer patches")
        args.writer_patches = args.writer_patches.resolve(strict=True)
    for lane in args.lanes:
        prepare(args, lane)
