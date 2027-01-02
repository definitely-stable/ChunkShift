"""REPO-REMOTE-005. Short, fixed correctness trials against two local S3 endpoints."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import signal
import subprocess
from threading import Barrier

import botocore

from . import local_session
from .session import _tag


EXPERIMENT = "REPO-REMOTE-005"
PACK = "packs/fixture.pack"
BODY = b"".join(hashlib.sha256(f"local-{i}".encode()).digest() for i in range(257))[:8193]
CREATE = {"If-None-Match": "*"}
STALE = '"stale-test-etag"'
PROVIDERS = ("seaweedfs", "miniflare")
RACES = 6


def exact(reply, expected, etag, offset=None):
    fields = reply.headers
    if (reply.body != expected or fields.get("ETag") != _tag(etag)
            or fields.get("Content-Length") != str(len(expected))
            or {"Content-Encoding", "Transfer-Encoding"} & fields.keys()):
        return False
    if offset is None:
        return reply.status == 200 and "Content-Range" not in fields
    extent = f"bytes {offset}-{offset + len(expected) - 1}/{len(BODY)}"
    return reply.status == 206 and fields.get("Content-Range") == extent


class Trial:
    def __init__(self, session):
        self.session = session
        self.samples = {}
        self.checks = {}

    def send(self, case, method, key, data=None, headers=None, *, mode="signed", barrier=None):
        reply = self.session._request(method, key, data, headers, mode=mode, barrier=barrier)
        # No auth material, URLs, response text or request payloads in evidence.
        self.samples[case] = [reply.status, reply.error, len(reply.body)]
        return reply

    def ranges(self):
        put = self.send("pack-create", "PUT", PACK, BODY, CREATE)
        tag = _tag(put.headers.get("ETag"))
        self.checks["pack-create"] = put.status == 200
        anon = self.send("anonymous", "GET", PACK, mode="anonymous")
        self.checks["anonymous-denied"] = ((anon.status, anon.error) in {
            (400, "InvalidArgument"), (403, "AccessDenied")} and anon.body != BODY)
        self.checks["immutable-create-only"] = self.send(
            "pack-duplicate", "PUT", PACK, b"wrong", CREATE).status == 412
        full = self.send("pack-full", "GET", PACK, headers={"If-Match": tag})
        self.checks["pack-unchanged"] = exact(full, BODY, tag)
        fields = {}
        for mode in ("signed", "presigned"):
            for name, condition, status in (
                    ("range", {"Range": "bytes=7-4103", "If-Match": tag}, 206),
                    ("stale", {"Range": "bytes=7-4103", "If-Match": STALE}, 412),
                    ("outside", {"Range": "bytes=8193-8210", "If-Match": tag}, 416)):
                case = f"{mode}-{name}"
                reply = self.send(case, "GET", PACK, headers=condition, mode=mode)
                self.checks[case] = reply.status == status
                if status == 206:
                    self.checks[case] = exact(reply, BODY[7:4104], tag, 7)
                    fields[case] = reply.headers
        return fields

    def references(self):
        absent = "ref-missing.head"
        missing = self.send("missing-cas", "PUT", absent, b"wrong", {"If-Match": STALE})
        missing_read = self.send("missing-read", "GET", absent)
        self.checks["missing-still-absent"] = missing.status in (404, 412) and missing_read.status == 404

        key, first, second = "ref-main.head", b"head-1", b"head-2"
        put = self.send("ref-create", "PUT", key, first, CREATE, mode="presigned")
        old = _tag(put.headers.get("ETag"))
        changed = self.send("ref-cas", "PUT", key, second, {"If-Match": old}, mode="presigned")
        new = _tag(changed.headers.get("ETag"))
        fresh = self.send("ref-fresh", "GET", key, headers={"If-Match": new, "Cache-Control": "no-cache, no-store"})
        self.checks["ref-update"] = put.status == changed.status == 200 and new != old and exact(fresh, second, new)
        self.checks["stale-ref-read"] = self.send(
            "ref-stale", "GET", key, headers={"If-Match": old}).status == 412
        stale = self.send("ref-stale-cas", "PUT", key, b"wrong", {"If-Match": old}, mode="presigned")
        final = self.send("ref-reread", "GET", key)
        self.checks["stale-ref-write"] = stale.status == 412 and exact(final, second, new)

        # A -> B -> A probes validator reuse. Actual publication must advance its sequence.
        again = self.send("ref-repeat-bytes", "PUT", key, first, {"If-Match": new})
        current = _tag(again.headers.get("ETag"))
        repeated = self.send("ref-repeat-read", "GET", key)
        self.checks["aba-control"] = again.status == 200 and exact(repeated, first, current)
        return old == current

    def race(self, kind, number):
        case = f"{kind}-{number}"
        key = f"refs/{case}.head"
        condition = CREATE
        if kind == "cas":
            seed = self.send(case + "-seed", "PUT", key, b"initial", CREATE)
            self.checks[case + "-seed"] = seed.status == 200
            condition = {"If-Match": _tag(seed.headers.get("ETag"))}
        bodies = [f"winner-{case}-{i}".encode() for i in (0, 1)]
        # Separate sockets, both authenticated and connected before releasing either PUT.
        barrier = Barrier(2)
        with ThreadPoolExecutor(2) as pool:
            writers = [pool.submit(self.send, case + f"-writer{i}", "PUT", key, bodies[i], condition,
                                   mode=mode, barrier=barrier)
                       for i, mode in enumerate(("signed", "presigned"))]
            results = [f.result() for f in writers]
        statuses = [result.status for result in results]
        final = self.send(case + "-read", "GET", key, headers={"Cache-Control": "no-cache, no-store"})
        winner = next((i for i in (0, 1) if bodies[i] == final.body), None)
        stale = self.send(case + "-stale", "PUT", key, b"wrong-after-commit", condition)
        verify = self.send(case + "-reread", "GET", key)
        matched = False
        if winner is not None and statuses[winner] == 200:
            tag = results[winner].headers.get("ETag")
            matched = exact(final, bodies[winner], tag) and exact(verify, bodies[winner], tag)
        self.checks[case] = sorted(statuses) == [200, 412] and stale.status == 412 and matched
        return winner


def exercise(provider, tools):
    started = datetime.now(timezone.utc).isoformat()
    with local_session(provider, tools=tools, max_object_bytes=65536) as session:
        trial = Trial(session)
        fields = trial.ranges()
        reused = trial.references()
        winners = {kind: [trial.race(kind, i) for i in range(RACES)] for kind in ("new", "cas")}
        # SeaweedFS needs a separate signed CreateBucket before the trial.
        setup = int(provider == "seaweedfs")
        return {
            "started_utc": started, "loopback_listeners": session.listeners,
            "setup_requests": setup, "requests": len(trial.samples) + setup,
            "samples": trial.samples, "range_headers": fields, "checks": trial.checks,
            "same_bytes_reuse_etag": reused, "winners": winners,
            "passed": all(trial.checks.values()),
        }


def metadata(tools, sequence, development):
    path = Path(__file__).resolve().parent

    def git(*args):
        return subprocess.check_output(["git", "-C", str(path), *args], text=True).strip()

    commit = git("rev-parse", "HEAD")
    dirty = bool(git("status", "--porcelain"))
    if dirty and not development:
        raise RuntimeError("Run from a clean tree, or use --development without a RunId")
    definition = hashlib.sha256()
    for name in sorted(git("ls-files").splitlines()):
        definition.update(name.encode() + b"\0" + hashlib.sha256((path / name).read_bytes()).digest())

    def version(module):
        return json.loads((tools / "node_modules" / module / "package.json").read_text())["version"]

    def binary(file):
        with file.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()

    def cpu():
        return next(v.split(":", 1)[1].strip() for v in Path("/proc/cpuinfo").read_text().splitlines()
                    if v.startswith("model name"))

    if platform.system() != "Linux" or platform.machine() != "x86_64":
        raise RuntimeError("These pinned server builds require Linux x64")
    weed_digest = binary(tools / "bin/weed")
    workerd_digest = binary(tools / "node_modules/@cloudflare/workerd-linux-64/bin/workerd")
    if (weed_digest != "b4734c8bd2fe437b103e814c6b55110809aab4d3582c6a8fdb8d918777e7c67a"
            or workerd_digest != "2fd184b4c58d85c1379668be2e3bd8531ef4ea37a455cc1c56e293974618169e"
            or version("miniflare") != "5.20261217.1" or botocore.__version__ != "1.45.11"):
        raise RuntimeError("Use the pinned provider builds and botocore from prepare.sh")
    if (version("ws") != "8.23.4" or (tools / "node_modules/miniflare/node_modules/ws").exists()
            or (tools / "package-lock.json").read_bytes() != (path / "package-lock.json").read_bytes()):
        raise RuntimeError("Install the patched, locked Miniflare dependencies in a fresh directory")
    started = datetime.now(timezone.utc)
    run_id = f"{EXPERIMENT}/RUN-{started:%Y%m%d}-{sequence:03d}-{commit[:7]}-linux-x64"
    return {
        "experiment_id": EXPERIMENT, "run_id": None if development else run_id, "issues": [13, 148],
        "started_utc": started.isoformat(), "commit": commit, "dirty_tree": dirty,
        "definition_sha256": definition.hexdigest(),
        "workload": {"id": "local-s3-v1", "fixture_bytes": len(BODY),
                     "fixture_sha256": hashlib.sha256(BODY).hexdigest(),
                     "pair_trials_per_condition": RACES, "connection": "one HTTP/1.1 TCP socket per request"},
        "environment": {
            "os": platform.platform(), "distribution": platform.freedesktop_os_release()["PRETTY_NAME"],
            "cpu": cpu(), "cpus": sorted(os.sched_getaffinity(0)),
            "python": platform.python_version(), "botocore": botocore.__version__,
            "node": subprocess.check_output(["node", "--version"], text=True).strip(),
            "miniflare": version("miniflare"), "workerd": version("workerd"), "ws": version("ws"),
            "workerd_sha256": workerd_digest, "seaweedfs": "4.60", "weed_sha256": weed_digest,
        },
        "sample_fields": ["HTTP status", "S3 error or null", "response body bytes"],
        "writer_modes": ["SigV4 header", "SigV4 URL"],
    }


def main():
    parser = ArgumentParser()
    parser.add_argument("--tools", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--sequence", type=int, default=1)
    parser.add_argument("--development", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.sequence <= 999:
        parser.error("Use a unique sequence number in 1..999")
    if args.output.exists():
        parser.error("Use a new result location")
    result = metadata(args.tools, args.sequence, args.development)
    result["lanes"] = {name: exercise(name, args.tools) for name in PROVIDERS}
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(result, output, sort_keys=True, indent=2)
        output.write("\n")
    for name, lane in result["lanes"].items():
        failed = [check for check, ok in lane["checks"].items() if not ok]
        print(f"{name}: {lane['requests']} requests, {len(lane['checks'])} checks, failures {failed}")
    return int(not all(lane["passed"] for lane in result["lanes"].values()))


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    raise SystemExit(main())
