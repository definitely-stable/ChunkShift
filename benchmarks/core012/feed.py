"""Populate a fresh, flat source for the pinned package and compatibility checks."""
import argparse
from pathlib import Path
import shutil
import urllib.request

from corpus import RUNTIMES
from hosts import packages, require, sha, write

# Build tools and 8.0 reference packs resolved by SDK 10.0.204.
PINS = {
    **packages.PINNED,
    "Microsoft.NET.ILLink.Tasks/10.0.8": "204cb4d94a7f5f33f36dc42d11e3f6966b04e858e249f5464b6858402c163195",
    "Microsoft.NET.ILLink.Tasks/8.0.27": "b764791e12a062dcd45fcdf50c2c65024cff406cb3d6d99d72a893db804efc53",
    "Microsoft.CodeAnalysis.PublicApiAnalyzers/5.6.0": "d3ea70f5682d7538e628e8bfff90632649e7702d9e4ebf365c643ed82ee1e510",
    "Microsoft.NETCore.App.Ref/8.0.27": "17f14bd29b65bb009fc4de12f77fd400ab387d1b722fe0f836848f739086c89a",
    "Microsoft.AspNetCore.App.Ref/8.0.27": "9f006b305013170a494b58aaf417febef590d5d0c67ab80cb98f34f6d52aa3ad",
    "Microsoft.WindowsDesktop.App.Ref/8.0.27": "3e2d4386b8cbe82a3cda500652e15233931588cdc30c2ab31e1868197fb02b88",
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
