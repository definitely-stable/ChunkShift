"""Materialize the pinned REPO-VERIFY-002 restore histories from local inputs."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[2]
FILES_SHA256 = {
    "source": "5fdc5a67e2a0e88fee6773f8aaa4557f353ad21ebba776e52b49a48c54cf4ba0",
    "managed": "f58f88f18d32d6d608ef69831a882d4bb5cbe54432449d7763391dcca327c8f2",
}
COMMITS = (
    "da1ea6f1277ec420896241478841b79bf6d660f3",
    "9ff88f6ef88a2b89adfda08f789badf6b8be0a03",
    "4f73788a7a32a93c0c09a43acc4bf3155230f287",
)
SOURCE_ROOTS = ("benchmarks", "docs/architecture", "src", "tests", "tools")
BUILD_HOST = (
    "Microsoft.Bcl.AsyncInterfaces", "Microsoft.Build.Locator",
    "Microsoft.CodeAnalysis.Workspaces.MSBuild.Contracts", "Microsoft.IO.Redist",
    "System.Buffers", "System.IO.Pipelines", "System.Memory", "System.Numerics.Vectors",
    "System.Runtime.CompilerServices.Unsafe", "System.Text.Encodings.Web",
    "System.Text.Json", "System.Threading.Tasks.Extensions",
)


def git(*args):
    return subprocess.check_output(["git", "--no-lazy-fetch", "--no-replace-objects", *args], cwd=ROOT)


def source_files(commit):
    tree = git("ls-tree", "-rlz", commit, "--", *SOURCE_ROOTS)
    selected = {}
    for entry in tree.rstrip(b"\0").split(b"\0"):
        fields, path = entry.split(b"\t", 1)
        mode, kind, oid, size = fields.split()
        if (kind == b"blob" and mode in (b"100644", b"100755") and
                path.endswith((b".cs", b".md")) and int(size) >= 24 * 1024):
            selected[path.decode()] = oid.decode()
    for path in sorted(selected):
        yield path, git("cat-file", "blob", selected[path])


def sdk_bytes(root, path):
    file = root / path
    if not file.is_file() or file.resolve() != file or file.stat().st_size > 1024 * 1024:
        raise ValueError(f"Missing or unexpected SDK artifact: {file}")
    return file.read_bytes()


def sdk_files(root, sdk, runtime):
    host = f"sdk/{sdk}/DotnetTools/dotnet-format/BuildHost-net472"
    templates = f"templates/{runtime}/microsoft.dotnet.common"
    release = sdk.rsplit(".", 1)[0]
    paths = [f"{host}/{name}.dll" for name in BUILD_HOST]
    paths += [f"{templates}.itemtemplates.{sdk}.nupkg",
              f"{templates}.projecttemplates.{release}.{sdk}.nupkg"]
    for path in sorted(paths):
        yield path, sdk_bytes(root, path)


def snapshots(dataset, sdk10, sdk11):
    if dataset == "source":
        for commit in COMMITS:
            yield dict(snapshot="git-" + commit[:12], commit=commit), source_files(commit)
        return

    for location, sdk, runtime, commit in (
        (sdk10, "10.0.405", "10.0.16", "13555f31c663b9fca05fc48a172e8be68c334d5c"),
        (sdk11, "11.0.101", "11.0.1", "d203efbcc95e6e682202de9bfe890a1bfd20a3f9"),
    ):
        location = location or os.environ.get("DOTNET_ROOT")
        if not location:
            raise ValueError(f"Supply --sdk{sdk[:2]} or DOTNET_ROOT for SDK {sdk}")
        root = Path(location).resolve()
        version = sdk_bytes(root, f"sdk/{sdk}/.version").decode().splitlines()
        if version[:3] != [commit, sdk, "linux-x64"]:
            raise ValueError(f"Expected the Linux x64 SDK {sdk} in {root}")
        yield dict(snapshot="sdk-" + sdk, sdk=sdk, runtime=runtime, commit=commit,
                   archive=f"dotnet-sdk-{sdk}-linux-x64.tar.gz"), sdk_files(root, sdk, runtime)


def materialize(out, dataset, sdk10=None, sdk11=None):
    out = Path(out).resolve()
    if out.is_relative_to(ROOT) or dataset not in FILES_SHA256:
        raise ValueError("Choose source or managed and a directory outside the checkout")
    target = out / dataset
    if target.exists():
        raise FileExistsError(target)

    # Validate the complete inventory, including snapshot and file order, before
    # writing any payload. Both histories together contain under 7 MiB of blobs.
    history = []
    rows = ["snapshot\tpath\tlength\tsha256\n"]
    blobs = {}
    logical = 0
    for origin, files in snapshots(dataset, sdk10, sdk11):
        history.append(origin)
        for path, data in files:
            digest = hashlib.sha256(data).hexdigest()
            rows.append(f"{origin['snapshot']}\t{path}\t{len(data)}\t{digest}\n")
            blobs[digest] = data
            logical += len(data)

    inventory = "".join(rows).encode()
    fingerprint = hashlib.sha256(inventory).hexdigest()
    if fingerprint != FILES_SHA256[dataset]:
        raise ValueError(f"Unexpected {dataset} files.tsv SHA-256: {fingerprint}")
    provenance = dict(dataset=dataset, snapshots=history, files_sha256=fingerprint,
                      rows=len(rows) - 1, logical_bytes=logical, unique_files=len(blobs),
                      unique_bytes=sum(map(len, blobs.values())))
    target.mkdir(parents=True)
    (target / "blobs").mkdir()
    for digest, data in blobs.items():
        (target / "blobs" / digest).write_bytes(data)
    (target / "provenance.json").write_bytes((json.dumps(provenance, indent=2) + "\n").encode())
    (target / "files.tsv").write_bytes(inventory)
    return provenance


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--dataset", choices=FILES_SHA256, help="Default: both histories")
    parser.add_argument("--sdk10", type=Path, help="Linux x64 SDK 10.0.405 root (default DOTNET_ROOT)")
    parser.add_argument("--sdk11", type=Path, help="Linux x64 SDK 11.0.101 root (default DOTNET_ROOT)")
    args = parser.parse_args()
    for name in [args.dataset] if args.dataset else FILES_SHA256:
        result = materialize(args.out, name, args.sdk10, args.sdk11)
        print(result["files_sha256"], f"{name}/files.tsv")
