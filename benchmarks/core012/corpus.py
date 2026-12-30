"""Materialize the pinned 0.1.2 development workloads outside the timed process."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
from zipfile import ZipFile

REVISION = "4a7ffea36137d0c04a7ebb6372f7ecfded7e7b8c"
RUNTIMES = (
    ("10.0.8", "9fd601a3aed96ea90a7e369b3208afdab4675e0516290277d3525ddecac145eb",
     "e6f53b00de3488acc8f0c72c9a8bc6349cbbac39f5dfedc8aebf4f22ce4ef7ac"),
    ("10.0.16", "6a811607ee89e2927046bf0786cf8c8d0acbb884dbd2a6606cac3ad6f0ba234d",
     "cf83ea343eff6c46193cfc4dce02480338cb34a620e00e8d47452424d3ae52d8"),
)
MEMBER = "runtimes/linux-x64/lib/net10.0/System.Private.CoreLib.dll"
MIB = 1 << 20


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_tree(root):
    # Read the content by Git blob to avoid a dependence on checkout EOL settings.
    tree = subprocess.check_output(["git", "ls-tree", "-rlz", REVISION])
    entries = []
    for line in tree.split(b"\0"):
        if not line:
            continue
        meta, name = line.split(b"\t", 1)
        mode, kind, oid, size = meta.split()
        if kind == b"blob" and mode in (b"100644", b"100755") and int(size) <= 65536:
            entries.append((name.decode(), oid.decode(), int(size)))
    selected = sorted(entries)[:2048]
    if len(selected) != 2048:
        raise ValueError("incomplete git tree")
    root.mkdir()
    with subprocess.Popen(["git", "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as git:
        for index, (_, oid, size) in enumerate(selected):
            git.stdin.write((oid + "\n").encode())
            git.stdin.flush()
            if git.stdout.readline().split() != [oid.encode(), b"blob", str(size).encode()]:
                raise ValueError(f"Git object mismatch at {index}")
            data = git.stdout.read(size)
            if len(data) != size or git.stdout.read(1) != b"\n":
                raise ValueError(f"truncated Git object {oid}")
            (root / f"{index:04}.bin").write_bytes(data)
        git.stdin.close()
        if git.wait():
            raise ValueError("git cat-file failed")
    return selected


def materialize(root, feed):
    root.mkdir(parents=True, exist_ok=False)
    selected = write_tree(root / "tree")
    (root / "tree.json").write_bytes((json.dumps(selected, ensure_ascii=True) + "\n").encode())
    for version, pkg, content in RUNTIMES:
        path = feed / f"microsoft.netcore.app.runtime.linux-x64.{version}.nupkg"
        if digest(path) != pkg:
            raise ValueError(f"package identity drift: {version}")
        with ZipFile(path) as archive:
            data = archive.read(MEMBER)
        if hashlib.sha256(data).hexdigest() != content:
            raise ValueError(f"runtime content drift: {version}")
        (root / f"runtime-{version}.dll").write_bytes(data)
    # Independent files for concurrency. Every size uses the same deterministic prefix.
    for size in (1, 4, 16, 64, 256, 384):
        with (root / f"seq-{size}.bin").open("xb") as f:
            for index in range(size):
                block = hashlib.shake_256(f"ChunkShift-core012/{index}".encode()).digest(MIB)
                f.write(block)
                if size == 256:
                    with (root / f"part-{index // 32}.bin").open("ab") as part:
                        part.write(block)
    rows = {p.name: [p.stat().st_size, digest(p)] for p in sorted(root.iterdir()) if p.is_file()}
    rows["tree"] = [sum(row[2] for row in selected), len(selected), sum(row[2] == 0 for row in selected)]
    manifest = root / "inputs.json"
    manifest.write_bytes((json.dumps(rows, sort_keys=True, indent=2) + "\n").encode())
    print(digest(manifest), manifest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--runtime-feed", type=Path, required=True)
    args = parser.parse_args()
    materialize(args.root, args.runtime_feed)
