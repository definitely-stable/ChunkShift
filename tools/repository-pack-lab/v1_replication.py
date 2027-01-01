"""Loopback HTTP transfer of checked #145 lifecycle outputs. One connection per pass."""

import argparse
from contextlib import closing
from datetime import datetime, timezone
from functools import cache
from hashlib import file_digest, sha256
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import shutil
from statistics import median
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic_ns

from v1_bandwidth import BLOCK, RATE, SharedLink, replay
import v1_lifecycle as life
from v1_scale import REPO, fingerprint, metadata, require
from v1_segments import is_hash

REFERENCE = REPO / "docs/research/results/data/REPO-INDEX-002-20261231-009/results.json"
PIN = "a3a37d81eaabb32157f06e7fbbb9e744876f55b1ab69780951f44137321a35f7"
DELAY_MS = 8
FILES = ("v1_replication.py", "V1-REPLICATION.md", "v1_bandwidth.py", "v1_http_origin.py",
         "v1_lifecycle.py", "v1_first.py", "v1_scale.py", "v1_segments.py",
         "v1_section_oracle.py", "v1_segment_oracle.py")


@cache
def catalogs():
    require(fingerprint(REFERENCE) == PIN, "Lifecycle record changed")
    data = json.loads(REFERENCE.read_bytes())
    life.audit(data)
    return {k: bytes.fromhex(v) for k, v in data["checks"]["mixed"]["gic"].items()}


def plan(stage, mode):
    def objects(key):
        return life.objects(catalogs()[key], mode == "e2")

    before = {}
    if stage in ("compact", "localized"):
        before = objects("stable") | objects("changes" if stage == "compact" else "single")
    snapshot = objects(stage)
    return snapshot, {name: n for name, n in snapshot.items() if name not in before}


def schedule():
    for r in range(4):
        for stage in life.STAGES[r:] + life.STAGES[:r]:
            for mode in life.MODES[::-1 if r % 2 else 1]:
                yield r, stage, mode


class Sink(BaseHTTPRequestHandler):
    """Single writer. Accept only the explicit files of this pass in a private directory."""
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True
    timeout = 5

    def log_message(self, *args):
        pass

    def do_PUT(self):
        item = self.server.allowed.get(self.path)
        if not item or self.headers.get_all("If-None-Match") != ["*"]:
            return self.send_error(400)
        target, size, expected = item
        if target.exists():
            return self.send_error(412)
        if self.headers.get_all("Content-Length") != [str(size)] or "Transfer-Encoding" in self.headers:
            return self.send_error(400)
        digest = sha256()
        with target.open("xb") as dest:
            while size:
                block = self.rfile.read(min(size, BLOCK))
                if not block:
                    break
                digest.update(block)
                dest.write(block)
                size -= len(block)
        if size or digest.hexdigest() != expected:
            target.unlink()
            return self.send_error(400)
        self.server.saved.append(target.name)
        self.server.stop.wait(DELAY_MS / 1000)
        self.send_response(201)
        self.send_header("Content-Length", "0")
        self.send_header("ETag", f'"{expected}"')
        self.end_headers()


def upload(source, changed, target):
    pace = SharedLink()
    stop = Event()

    def blocks(stream):
        while block := stream.read(BLOCK):
            pace({"phase": 0, "connection": 1}, len(block), stop)
            yield block

    with HTTPServer(("127.0.0.1", 0), Sink) as server:
        server.stop, server.saved, server.allowed = stop, [], {}
        for name, n in changed.items():
            with (source / name).open("rb") as src:
                server.allowed["/" + name] = target / name, n, file_digest(src, "sha256").hexdigest()
        thread = Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        try:
            with closing(HTTPConnection(*server.server_address, timeout=5)) as http:
                start = monotonic_ns()
                http.connect()
                sock = http.sock
                for name, size in changed.items():
                    path = "/" + name
                    with (source / name).open("rb") as src:
                        http.request("PUT", path, blocks(src), {"Content-Length": str(size), "If-None-Match": "*"})
                    with http.getresponse() as response:
                        require(response.status == 201 and response.getheader("Content-Length") == "0"
                                and response.getheader("ETag") == f'"{server.allowed[path][2]}"'
                                and response.read() == b"" and http.sock is sock, "PUT acknowledgement")
                elapsed = monotonic_ns() - start
                http.request("PUT", "/" + next(iter(changed)), b"", {"If-None-Match": "*"})
                with http.getresponse() as response:
                    require(response.status == 412 and server.saved == list(changed), "Overwrite or PUT order")
        finally:
            stop.set()
            server.shutdown()
            thread.join()
    return dict(puts=len(changed), bytes=sum(changed.values()), ns=elapsed, charges=pace.charges[0], duplicate=412)


def transfer(source, stage, mode):
    snapshot, changed = plan(stage, mode)
    require(all((source / name).stat().st_size == n for name, n in snapshot.items()), "Wrong source length")
    gic = catalogs()[stage]
    if mode == "e2":
        life.verify(source / next(iter(snapshot)), gic[-32:].hex(), full=False)
    else:
        for name in snapshot:
            data = (source / name).read_bytes()
            require(data == gic if name.endswith(".gic") else
                    sha256(data[:-32]).digest() == data[-32:] == bytes.fromhex(name[:64]), "Wrong source pin")

    with TemporaryDirectory() as store, TemporaryDirectory() as client:
        for name in snapshot.keys() - changed.keys():
            shutil.copyfile(source / name, Path(store) / name)
        put = upload(source, changed, Path(store))
        get = life.download(Path(store), snapshot, Path(client), delay_ms=DELAY_MS, pace=SharedLink())
        for name in snapshot:
            with (Path(client) / name).open("rb") as dest, (source / name).open("rb") as src:
                require(file_digest(dest, "sha256").digest() == file_digest(src, "sha256").digest(), "Round trip")
        return put, get


def audit(data):
    start = datetime.fromisoformat(data["startedUtc"])
    source, commit, seq = data["sourceSha256"], data["commit"], data["sequence"]
    require(data["dirty"] is False and data["issues"] == [145] and data["experiment"] == life.EXPERIMENT
            and data["reference"] == PIN and (data["delayMs"], data["bytesPerSecond"]) == (DELAY_MS, RATE)
            and len(bytes.fromhex(commit)) == 20 and len(seq) == 3 and seq.isdigit()
            and data["runId"] == f"{life.EXPERIMENT}/RUN-{start:%Y%m%d}-{seq}-{commit[:7]}-linux-x64"
            and datetime.fromisoformat(data["finishedUtc"]) > start and set(source) == set(FILES)
            and all(is_hash(h) for h in source.values())
            and sha256(json.dumps(source, sort_keys=True).encode()).hexdigest() == data["definitionSha256"],
            "Provenance")
    for key, row in zip(schedule(), data["samples"], strict=True):
        require((row["round"], row["stage"], row["mode"]) == key and row["put"]["duplicate"] == 412, "Order")
        snapshot, changed = plan(key[1], key[2])
        for method, objects in (("get", snapshot), ("put", changed)):
            s = row[method]
            require(s[method + "s"] == len(objects) and s["bytes"] == sum(objects.values())
                    and type(s["ns"]) is int and s["ns"] >= len(objects)*DELAY_MS*10**6 + s["bytes"]*10**9//RATE,
                    "Transfer totals")
            replay(s["charges"], [{"connection": 1, "sent": n} for n in objects.values()], s["ns"]/10**6)


def run(root, images, seq):
    require(not root.is_relative_to(REPO) and seq.isdigit() and len(seq) == 3, "Output and sequence")
    root.mkdir(exist_ok=False, parents=True)
    data = metadata(life.EXPERIMENT, seq, [145], FILES)
    require(not data["dirty"], "Use a clean checkout")
    data.update(sequence=seq, engine="Python HTTP/1.1", reference=PIN, delayMs=DELAY_MS,
                bytesPerSecond=RATE, samples=[])
    for r, stage, mode in schedule():
        source = images / f"mixed-{r}-{mode}" / (stage if stage in ("build", "recover") else "merge")
        put, get = transfer(source, stage, mode)
        data["samples"].append(dict(round=r, stage=stage, mode=mode, put=put, get=get))
    data["finishedUtc"] = datetime.now(timezone.utc).isoformat()
    audit(data)
    (root / "results.json").write_text(json.dumps(data, separators=(",", ":")) + "\n")
    return data


def report(data):
    print(data["runId"])
    for stage in life.STAGES:
        for mode in life.MODES:
            rows = [r for r in data["samples"] if r["stage"] == stage and r["mode"] == mode]
            for method in ("put", "get"):
                ms = [r[method]["ns"]/1e6 for r in rows]
                print(stage, mode, method, rows[0][method]["bytes"], [round(t, 2) for t in ms], round(median(ms), 2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--audit", action="store_true")
    parser.add_argument("--images", type=Path)
    parser.add_argument("--sequence", default="010")
    args = parser.parse_args()
    if args.audit:
        data = json.loads((args.root / "results.json").read_bytes())
        audit(data)
    else:
        require(args.images, "Specify --images")
        data = run(args.root.resolve(), args.images.resolve(), args.sequence)
    report(data)
