"""REPO-REMOTE-014. A private loopback HTTP/1.1 relay with one shared body budget."""

import argparse
import asyncio
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import re
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic_ns

from audit import logical
from origin import records, require, serve
from run import BIN, DLL, LAB, REPO, digest, revision, worker
from shaped_audit import acquisition, check, reference

RATE = 8 << 20
DELAY = 20_000_000
SLICE = 32 << 10
LOCAL = "127.0.0.1"
LIMIT = 16 << 10
ORDER = ("singles", "join", "multipart", "multipart", "join", "singles")


async def until(target):
    while (left := target - monotonic_ns()) > 0:
        await asyncio.sleep(left / 1e9)


async def envelope(reader):
    raw = await reader.readuntil(b"\r\n\r\n")
    lines = raw[:-4].decode("ascii").split("\r\n")
    fields = {}
    for line in lines[1:]:
        name, sep, value = line.partition(":")
        name = name.lower()
        require(sep and name not in fields, "unexpected or repeated header")
        fields[name] = value.strip()
    require("transfer-encoding" not in fields and "content-encoding" not in fields, "encoded stream")
    return raw, lines[0].split(" ", 2), fields


def validator(tag):
    require(re.fullmatch(r'"[!#-~]+"', tag), "expected a strong ETag")
    return sha256(tag.encode("ascii")).hexdigest()


class Relay:
    """One origin connection per downstream connection. No header or body rewriting."""

    def __init__(self, port, paths, row, epoch):
        self.port = port
        self.paths = paths
        self.row = row
        self.epoch = epoch
        self.link = asyncio.Lock()
        self.connections = 0

    async def connection(self, incoming, client):
        number = self.connections
        self.connections += 1
        upstream = None
        try:
            require(number < 70, "too many connections")
            responses, upstream = await asyncio.open_connection(LOCAL, self.port, limit=LIMIT)
            while True:
                try:
                    raw, (method, path, version), req = await envelope(incoming)
                except asyncio.IncompleteReadError as end:
                    require(not end.partial, "interrupted request")
                    return
                require(method == "GET" and version == "HTTP/1.1" and path in self.paths and
                        req.get("content-length", "0") == "0", "unexpected request")
                start = monotonic_ns()
                index = len(self.row["gets"])
                require(index < 67, "too many GETs")
                event = dict(connection=number, key=self.paths[path], ranges=req.get("range", ""),
                             match=validator(req["if-match"]) if "if-match" in req else "",
                             arrival=start - self.epoch)
                self.row["gets"].append(event)
                await until(start + DELAY)
                event["forward"] = monotonic_ns() - self.epoch
                upstream.write(raw)
                await upstream.drain()
                headers, (_, code, _), reply = await envelope(responses)
                size = int(reply["content-length"])
                require(0 < size <= 3 << 20, "unexpected body")
                event.update(headers=monotonic_ns() - self.epoch, size=size, code=int(code),
                             content=reply["content-type"], span=reply.get("content-range", ""),
                             tag=validator(reply["etag"]))
                client.write(headers)
                await client.drain()
                witness = sha256()
                while size:
                    body = await responses.readexactly(min(size, SLICE))
                    size -= len(body)
                    witness.update(body)
                    # Hold the common link until this write drains. Idle time buys no credit.
                    ready = monotonic_ns()
                    async with self.link:
                        begin = monotonic_ns()
                        await until(begin + (len(body) * 1_000_000_000 + RATE - 1) // RATE)
                        send = monotonic_ns()
                        client.write(body)
                        await client.drain()
                        self.row["charges"].append([index, len(body), ready - self.epoch,
                                                    begin - self.epoch, send - self.epoch,
                                                    monotonic_ns() - self.epoch])
                event["body"] = witness.hexdigest()
        finally:
            client.close()
            if upstream is not None:
                upstream.close()


async def collect(root, origin_port, paths, data, epoch):
    payload = logical()
    for i, mode in enumerate(ORDER):
        row = dict(mode=mode, start=monotonic_ns() - epoch, gets=[], charges=[], files=[])
        data["cells"].append(row)
        relay = Relay(origin_port, paths, row, epoch)
        folder = root / str(i)
        folder.mkdir()
        async with asyncio.timeout(40), asyncio.TaskGroup() as group:
            def accept(reader, writer):
                group.create_task(relay.connection(reader, writer))

            async with await asyncio.start_server(accept, LOCAL, 0, limit=LIMIT) as server:
                port = server.sockets[0].getsockname()[1]
                child = await asyncio.create_subprocess_exec(
                    "dotnet", DLL, mode, str(port), data["fixture"]["head"], cwd=folder,
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
                try:
                    output, _ = await child.communicate()
                    require(child.returncode == 0, "client failed")
                    row["client"] = json.loads(output)
                    require(all({"firstVerifiedTicks", "longestWaitTicks", "restoreTicks"} <= r.keys()
                                for r in row["client"]["reads"]), "instrumented client required")
                finally:
                    if child.returncode is None:
                        child.kill()
                        await child.wait()
        row["end"] = monotonic_ns() - epoch
        for n in range(2):
            file = folder / f"result-{n}"
            require(file.stat().st_size == len(payload) and file.read_bytes() == payload, "wrong file")
            row["files"].append(digest(file))


def capture(nginx, dest, serial):
    require(1 <= serial <= 999 and not dest.exists() and not dest.is_relative_to(REPO), "new external record required")
    commit = revision()
    require(digest(nginx) == reference()["nginx"], "use the pinned 009 nginx")
    program = (LAB / "Program.cs").read_text()
    require(all(k in program for k in ("firstVerifiedTicks", "longestWaitTicks", "restoreTicks")),
            "integrate the client timing fields before capture")
    start = datetime.now(timezone.utc)
    epoch = monotonic_ns()
    sources = [LAB / n for n in ("SHAPED.md", "Program.cs", "origin.py", "run.py", "audit.py",
                                  "shaped.py", "shaped_audit.py", "ChunkShift.Repository.StaticLab.csproj")]
    inputs = {str(p.relative_to(REPO)): digest(p) for p in [*sources, *BIN.glob("*.dll")]}
    version = subprocess.check_output([nginx, "-v"], stderr=subprocess.STDOUT, text=True, timeout=3).strip()
    runtimes = subprocess.check_output(["dotnet", "--list-runtimes"], text=True, timeout=3)
    data = dict(run=f"REPO-REMOTE-014/RUN-{start:%Y%m%d}-{serial:03}-{commit[:7]}-linux-x64",
                issues=[13, 148], revision=commit, dirty=False, inputs=inputs, started=start.isoformat(),
                engine="net10.0 Release JIT", processors=os.environ.get("DOTNET_PROCESSOR_COUNT"),
                tiered=os.environ.get("DOTNET_TieredCompilation"),
                version=version, nginx=digest(nginx), machine=platform.machine(), kernel=platform.release(),
                cpu=next(s.split(":")[1].strip() for s in Path("/proc/cpuinfo").read_text().splitlines()
                         if s.startswith("model name")), affinity=sorted(os.sched_getaffinity(0)),
                sdk=subprocess.check_output(["dotnet", "--version"], cwd=REPO, text=True, timeout=5).strip(),
                runtimes=[" ".join(line.split()[:2]) for line in runtimes.splitlines()],
                python=platform.python_version(), delayNs=DELAY, bodyRate=RATE, quantum=SLICE, cells=[])
    try:
        with TemporaryDirectory() as name:
            root = Path(name)
            data["fixture"] = worker(root / "writer", "make")
            objects = root / "writer/objects"
            paths = {"/" + f.relative_to(objects).as_posix(): f.suffix for f in objects.rglob("*")
                     if f.suffix in (".head", ".gen", ".root", ".gic", ".gix", ".csm", ".pack")}
            require(len(paths) == len(set(paths.values())) == 7, "unexpected writer inventory")
            data["metadata"] = {kind: digest(objects / path[1:]) for path, kind in paths.items() if kind != ".pack"}

            async def bounded(port):
                async with asyncio.timeout(90 - (monotonic_ns() - epoch) / 1e9):
                    await collect(root, port, paths, data, epoch)

            try:
                with serve(nginx, root) as ports:
                    asyncio.run(bounded(ports["origin"]))
            finally:
                if (root / "origin.jsonl").exists():
                    data["origin"] = records(root, "origin")
        require(revision() == commit and digest(nginx) == data["nginx"] and
                all(digest(REPO / k) == v for k, v in inputs.items()), "source or binary moved")
        data["elapsedNs"] = monotonic_ns() - epoch
        check(data)
        data["auditedNs"] = monotonic_ns() - epoch
        data["ended"] = datetime.now(timezone.utc).isoformat()
        acquisition(data)
        data["complete"] = True
    finally:
        data.setdefault("ended", datetime.now(timezone.utc).isoformat())
        with dest.open("x", encoding="utf-8") as file:
            json.dump(data, file, sort_keys=True, separators=(",", ":"))
            file.write("\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("nginx", type=Path)
    parser.add_argument("dest", type=Path)
    parser.add_argument("serial", type=int)
    args = parser.parse_args()
    require(platform.system() == "Linux" and platform.machine() == "x86_64", "Linux x64 only")
    capture(args.nginx.resolve(strict=True), args.dest.resolve(), args.serial)
