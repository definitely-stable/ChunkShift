"""One local static distribution screen. The installed nginx is supplied explicitly."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import platform
import shutil
import subprocess
from tempfile import TemporaryDirectory
import time

from audit import audit, cells, logical
from origin import serve, records, require


LAB = Path(__file__).resolve().parent
REPO = LAB.parents[1]
BIN = LAB / "bin/Release/net10.0"
DLL = BIN / "ChunkShift.Repository.PackLab.dll"


def revision():
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=REPO, text=True).strip()
    require(not git("status", "--porcelain"), "Use a clean checkout")
    return git("rev-parse", "HEAD")


def digest(path):
    with path.open("rb") as source:
        return sha256(source.read()).hexdigest()


def worker(root, *args):
    root.mkdir()
    raw = subprocess.check_output(["dotnet", DLL, *args], cwd=root,
                                  stdin=subprocess.DEVNULL, timeout=40)
    return json.loads(raw)


def capture(nginx, dest, serial):
    commit = revision()
    version = subprocess.check_output([nginx, "-v"], stderr=subprocess.STDOUT, text=True).strip()
    start = datetime.now(timezone.utc)
    paths = [LAB / n for n in ("README.md", "Program.cs", "origin.py", "run.py", "audit.py")]
    paths.extend(BIN / n for n in (DLL.name, "ChunkShift.dll", "ChunkShift.Repository.dll"))
    inputs = {str(p.relative_to(REPO)): digest(p) for p in paths}
    stamp = start.strftime("%Y%m%d")
    require(1 <= serial <= 999 and not dest.exists(), "Use a new serial and destination")
    data = dict(run=f"REPO-REMOTE-009/RUN-{stamp}-{serial:03}-{commit[:7]}-linux-x64",
                revision=commit, inputs=inputs, started=start.isoformat(), version=version,
                nginx=digest(nginx), machine=platform.machine(), python=platform.python_version(), cells=[])
    payload = logical()
    try:
        with TemporaryDirectory() as name:
            root = Path(name)
            fixture = worker(root / "writer", "make")
            data["fixture"] = fixture
            for index, (service, mode) in enumerate(cells()):
                # One empty edge cache per cell. Only the second pass within
                # a cell reuses the process, metadata and any edge cache.
                cell = root / str(index)
                cell.mkdir()
                (cell / "writer").symlink_to(root / "writer", target_is_directory=True)
                row = dict(service=service, mode=mode)
                data["cells"].append(row)
                client = cell / "reader"
                with serve(nginx, cell) as ports:
                    start_ns = time.monotonic_ns()
                    row["client"] = worker(client, mode, str(ports[service]), fixture["head"])
                    row["elapsedNs"] = time.monotonic_ns() - start_ns
                    for i in range(2):
                        require((client / f"result-{i}").read_bytes() == payload, "wrong file")
                    if service == "edge":
                        restarted = cell / "new-reader"
                        row["restart"] = worker(restarted, "multipart", str(ports[service]), fixture["head"])
                        for i in range(2):
                            require((restarted / f"result-{i}").read_bytes() == payload, "wrong hot file")
                row["direct"] = records(cell, service)
                if service == "edge":
                    row["origin"] = records(cell, "origin")
        require(revision() == commit and all(digest(REPO / k) == v for k, v in inputs.items()),
                "source or binary moved")
        audit(data)
        data["complete"] = True
    finally:
        data["ended"] = datetime.now(timezone.utc).isoformat()
        with dest.open("x", encoding="utf-8") as file:
            json.dump(data, file, sort_keys=True, separators=(",", ":"))
            file.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("nginx", type=Path)
    parser.add_argument("dest", type=Path)
    parser.add_argument("serial", type=int)
    args = parser.parse_args()
    require(platform.system() == "Linux" and platform.machine() == "x86_64" and shutil.which("dotnet"),
            "Linux x64 with .NET is required")
    capture(args.nginx.resolve(strict=True), args.dest.resolve(), args.serial)
