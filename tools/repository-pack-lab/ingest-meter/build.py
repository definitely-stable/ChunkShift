"""Build the REPO-INGEST-005 worker in a new private tree, never the product checkout."""
from hashlib import sha256
from pathlib import Path
import json
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
LAB = HERE.parent.relative_to(ROOT)
LIB = Path("src/ChunkShift.Repository")
PROJECT = LAB / "ChunkShift.Repository.PackLab.csproj"


def instrument(directory):
    changes = [
        ("PackEncoder", "using var digest = new ChunkDigest(key.HashSuite);", 0, "raw.Length"),
        ("PackWriter", "_digest.AppendData(bytes.Span);", 1, "bytes.Length"),
        ("PackIndex", "physical.AppendData(_header);", 2, "_header.Length"),
        ("PackIndex", "physical.AppendData(buffer.AsSpan(0, length));", 2, "length"),
        ("PackIndex", "physical.AppendData(_index);", 2, "_index.Length"),
        ("PackIndex", "physical.AppendData(_tailBytes);", 2, "_tailBytes.Length"),
    ]
    for file, line, channel, length in changes:
        path = directory / LIB / "Packs" / (file + ".cs")
        src = path.read_text(encoding="utf-8")
        if src.count(line) != 1:
            raise ValueError(f"unrecognized source for {line}")
        scope = f"IngestClock.Begin({channel}, {length})"
        replacement = (f"using var timer = {scope};\n        {line}" if channel == 0
                       else f"using ({scope}) {{ {line} }}")
        path.write_text(src.replace(line, replacement), encoding="utf-8")
    shutil.copyfile(HERE / "Cpu.cs.in", directory / LIB / "IngestClock.cs")


def files():
    paths = ["global.json", "Directory.Build.props", "Directory.Packages.props", "README.md",
             "src/ChunkShift", LIB.as_posix(), PROJECT.as_posix()]
    return subprocess.check_output(["git", "ls-files", "-z", "--", *paths],
                                   cwd=ROOT, text=True).strip("\0").split("\0")


def build(dest, timed):
    dest.mkdir()
    sources = {}
    for item in files():
        path = ROOT / item
        target = dest / item
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
        sources[item] = sha256(target.read_bytes()).hexdigest()
    for path in [HERE / "Probe.cs.in", HERE / "Cpu.cs.in", Path(__file__)]:
        sources[path.resolve().relative_to(ROOT).as_posix()] = sha256(path.read_bytes()).hexdigest()
    if timed:
        instrument(dest)
    source = (HERE / "Probe.cs.in").read_bytes()
    (dest / LAB / "Program.cs").write_bytes((b"#define METERED\n" if timed else b"") + source)
    (dest / "sources.json").write_text(json.dumps(sources, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    subprocess.run(["dotnet", "build", PROJECT, "-c", "Release", "-m:2",
                    "-p:UseSharedCompilation=false", "--disable-build-servers"], cwd=dest, check=True)


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[2] not in ("plain", "timed"):
        raise SystemExit("usage: build.py NEW_PRIVATE_DIRECTORY plain|timed")
    build(Path(sys.argv[1]).resolve(), sys.argv[2] == "timed")
