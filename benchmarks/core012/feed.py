"""Populate a fresh, flat source for the pinned package and compatibility checks."""
import argparse
from pathlib import Path
import shutil
import urllib.request

from corpus import RUNTIMES
from hosts import packages, require, sha, write

# Build tools and 8.0 reference packs resolved by SDK 10.0.405.
PINS = {
    **packages.PINNED,
    "Microsoft.NET.ILLink.Tasks/10.0.16": "134764dcc75bf66ab8e69ac8326eeb580df4ed6ac149a997db5e94bf38c38e45",
    "Microsoft.NET.ILLink.Tasks/8.0.34": "ee9ae4ff0d2123d8acd59f6db9a51f0ec0883c5b23dcb926f96d10238c1707ae",
    "Microsoft.CodeAnalysis.PublicApiAnalyzers/5.6.0": "d3ea70f5682d7538e628e8bfff90632649e7702d9e4ebf365c643ed82ee1e510",
    "Microsoft.NETCore.App.Ref/8.0.34": "accb7df24a176a7f0489ecaaa000bd8c70d535401d6d1af226212792875ec74a",
    "Microsoft.AspNetCore.App.Ref/8.0.34": "2deadd234f1a00ed1aaa16c50a10b96484d86f524b1c150015ff1b86b310f965",
    "Microsoft.WindowsDesktop.App.Ref/8.0.34": "5989566e437b7f1b1d9bb3c3ff4118a6b7306de6e58edff6d342afa9bfe032c0",
    **{f"Microsoft.NETCore.App.Runtime.linux-x64/{v}": digest for v, digest, _ in RUNTIMES},
}


def stage(destination, mirror):
    destination.mkdir(parents=True)
    for name, digest in PINS.items():
        key = name.lower()
        filename = key.replace("/", ".") + ".nupkg"
        target = destination / filename
        if mirror:
            shutil.copyfile(mirror / filename, target)
        else:
            url = f"https://api.nuget.org/v3-flatcontainer/{key}/{filename}"
            with urllib.request.urlopen(url, timeout=120) as stream, target.open("xb") as local:
                shutil.copyfileobj(stream, local)
        require(sha(target) == digest, f"package bytes differ: {name}")
        print(digest, filename, flush=True)
    write(destination / "archives.json", PINS)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    origin = parser.add_mutually_exclusive_group(required=True)
    origin.add_argument("--mirror", type=Path)
    origin.add_argument("--nuget", action="store_true", help="download exact archives from nuget.org")
    args = parser.parse_args()
    stage(args.out, args.mirror)
