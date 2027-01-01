"""Offline observations and byte oracle for REPO-REMOTE-011. CPython stdlib only."""
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
import struct
import sys

HERE = Path(__file__).resolve().parent
LAB = HERE.parent / "repository-remote-lab"
sys.path.insert(0, str(LAB))
from audit import LANES, PUBLISH, PROBE, payloads, redacted, require

EXPERIMENT = "REPO-REMOTE-011"
PROVIDERS = "0b3596b10042791c2f7bbda4c5561d389684f8754d475dfc84757cca57a53419"
ORIGINAL_PROVIDERS = "996e11ea4046b04254a014218fa4eef446fd9f114a94a65b1498bd9953c3fe63"
SOURCE = payloads()[0]
OFFSET, LENGTH = 13, 257
# Source-only check before any service run. Also re-derived from the CSM and GIXs in files().
CHUNKS = [151071, 87658, 121224, 76346, 26475, 61591]
INDEXED = 646  # Fixed 006 first manifest, six chunks, one block.
PREFIX = INDEXED - 5 * 36 - (16 + 8 + 16)  # One chunk, no BIDX.
PACK = len(SOURCE) + 168 + 6 * 60
SEGMENT = 64 + 62 + 76 + 32
BASE = 192 + (96 + 80 + 2 * 76) + (96 + 6 * 112) + INDEXED
FULL = BASE + PREFIX + 6 * SEGMENT
SELECTED = BASE + SEGMENT
WORKLOAD = dict(id="local-receipt-range-v1", content_sha256=sha256(SOURCE).hexdigest(),
                offset=OFFSET, length=LENGTH, metadata_bytes=8 << 20, full_files=16, scoped_files=5,
                segment_locations=1, parallelism=1, transport_attempts=1)
OUTPUTS = ("baseline", "stream", "file", "after")
PIN = "hits downloads ref_gets downloaded_bytes elapsed_us"
READ = "offset length frames requests received_bytes proof_bytes elapsed_us"
REJECT = "downloads ref_gets elapsed_us"
FIELDS = {
    "runtime": "major minor patch",
    "fixture": "source_bytes frames pack_bytes first_bytes selected_bytes prefix_bytes ordinal",
    "publish1": PUBLISH, "replay1": PUBLISH, "advance2": PUBLISH,
    "full": PIN, "cold": PIN, "warm": PIN, "current": PIN,
    "guards": "rejected downloads ref_gets", "scope": "rejected bindings emitted_bytes",
    "wrongVersion": PROBE, "moved": REJECT, "stale": REJECT, **dict.fromkeys(OUTPUTS, READ)
}

# Grant phases are ordered. Authorize the second ref comparison only after
# the nested update has consumed the complete publication budget.
META = dict(gen=1, root=1, gic=1, gix=6, csm=2)
OBJECTS = dict(META, pack=1)
PUTS = {"create_" + k: v for k, v in OBJECTS.items()}
ONE = dict(gen=1, root=1, gic=1, gix=1, csm=1)
BUDGETS = {
    "publish1": dict(OBJECTS, **PUTS, ref=2, create_ref=1),
    "replay1": dict(OBJECTS, ref=2),
    "full": dict(META, ref=2), "baseline": dict(pack=1), "guards": {},
    "cold": dict(ONE, ref=2), "scope": {}, "stream": dict(pack=1),
    "wrongVersion": dict(pack=1), "warm": dict(ref=2), "file": dict(pack=1),
    "moving": dict(ONE, ref=1), "advance2": dict(OBJECTS, **PUTS, ref=2, update_ref=1),
    "moved": dict(ref=1), "stale": dict(ref=1), "current": dict(ONE, ref=2), "after": dict(pack=1),
}


def parse(rows, fields):
    name, *values = fields
    require(name in FIELDS and name not in rows)
    require(all(v.isascii() and v.isdecimal() and len(v) <= 10 for v in values))
    rows[name] = dict(zip(FIELDS[name].split(), map(int, values), strict=True))


def audit(lane):
    rows = lane["rows"]
    require(set(rows) == set(FIELDS) and lane["grants"] == BUDGETS)
    require(all(type(v) is int for phase in lane["grants"].values() for v in phase.values()))
    for name, row in rows.items():
        require(set(row) == set(FIELDS[name].split()))
        require(all(type(v) is int and 0 <= v < (1 << 31) for v in row.values()))
        if "elapsed_us" in row:
            require(0 < row["elapsed_us"] <= 150_000_000)

    def exact(name, *values):
        names = [k for k in FIELDS[name].split() if k != "elapsed_us"]
        require(tuple(rows[name][k] for k in names) == values)

    require(rows["runtime"]["major"] == 10)
    first = CHUNKS[0]
    exact("fixture", len(SOURCE), 6, PACK, first, INDEXED, PREFIX, 0)
    exact("publish1", 12, 12, 2, 1, 0, 12, PACK + FULL)
    exact("replay1", 12, 0, 2, 0, 0, 0, PACK + FULL)
    exact("advance2", 12, 12, 2, 0, 1, 8, PACK + FULL)
    exact("full", 0, 11, 2, FULL + 256)
    for name in ("cold", "current"):
        exact(name, 0, 5, 2, SELECTED + 256)
    exact("warm", 5, 0, 2, 256)
    exact("guards", 4, 0, 0)
    exact("scope", 3, 0, 0)
    exact("wrongVersion", 1, 412, 0)
    exact("moved", 5, 2)
    exact("stale", 0, 1)
    for name in OUTPUTS:
        exact(name, OFFSET, LENGTH, 1, 1, first, 0)


def chunks(data, count):
    # This fixture has a single CBLK immediately after CORE.
    require(data[:4] == b"CSM1" and data[32:36] == b"CORE")
    block = 48 + struct.unpack_from("<Q", data, 40)[0]
    require(data[block:block + 4] == b"CBLK")
    require(struct.unpack_from("<QI", data, block + 8) == (28 + 36 * count, count))
    keys = block + 40
    return [(data[keys + 32 * i:keys + 32 * (i + 1)], n) for i, n in enumerate(
        struct.unpack_from(f"<{count}I", data, keys + 32 * count))]


def files(work, rows, granted):
    require({p.name for p in work.iterdir()} ==
            {"full", "selected", "recovered", *(name + ".bin" for name in OUTPUTS)})
    for name in OUTPUTS:
        with (work / (name + ".bin")).open("rb") as f:
            require(f.read(LENGTH + 1) == SOURCE[OFFSET:OFFSET + LENGTH])
    first = rows["fixture"]["first_bytes"]
    for folder, phase in (("full", "full"), ("selected", "cold"), ("recovered", "current")):
        path = work / folder
        names = {p.relative_to(path).as_posix() for p in path.rglob("*") if p.is_file()}
        require(names == granted[phase] | {".chunkshift-metadata-v1"})
        data = {}
        for name in granted[phase]:
            with (path / name).open("rb") as f:
                obj = f.read(FULL + 1)
            require(0 < len(obj) <= FULL)
            data[name] = obj
        require(sum(map(len, data.values())) == rows[phase]["downloaded_bytes"] - 256)
        manifests = [v for k, v in data.items() if k.endswith(".csm")]
        indexed, = (v for v in manifests if len(v) == INDEXED)
        entries = chunks(indexed, 6)
        require([n for _, n in entries] == CHUNKS and entries[0][1] == first)
        pos = 0
        for key, n in entries:
            require(n > 0 and sha256(SOURCE[pos:pos+n]).digest() == key)
            pos += n
        require(pos == len(SOURCE))
        if phase == "full":
            other, = (v for v in manifests if len(v) == PREFIX)
            require(chunks(other, 1) == entries[:1])
        # Each GIX consists of exactly one key and one direct-A location.
        ordinals = set()
        for name, obj in data.items():
            if not name.endswith(".gix"):
                continue
            require(len(obj) == SEGMENT and obj[:8] == b"CSGIDX01")
            require(sha256(obj[:-32]).digest() == obj[-32:] and Path(name).stem == obj[-32:].hex())
            require(struct.unpack_from("<H2xIII", obj, 12) == (2, 1, 0, 1))
            pack, i, start, raw, stored, encoding = struct.unpack_from("<IIQII4xH", obj, 96)
            require(0 <= i < 6 and pack == encoding == 0 and (obj[64:96], raw) == entries[i] and raw == stored)
            require(start == 64 + sum(n for _, n in entries[:i]))
            require(struct.unpack_from("<QI", obj, 190) == (PACK, 6))
            ordinals.add(i)
        require(ordinals == (set(range(6)) if phase == "full" else {0}))


def current_provider(digest, environment):
    require(digest == PROVIDERS and environment.get("ws") == "8.23.4")


def decision(record):
    require(record["experiment_id"] == EXPERIMENT and record["issues"] == [13, 148])
    require(record["passed"] is True and record["dirty_tree"] is False and record["workload"] == WORKLOAD)
    commit = record["commit"]
    start = datetime.fromisoformat(record["started_utc"])
    require(re.fullmatch(r"[a-f0-9]{40}", commit) is not None)
    prefix = f"{EXPERIMENT}/RUN-{start:%Y%m%d}-"
    require(re.fullmatch(prefix + r"(?!000)[0-9]{3}-" + commit[:7] + r"-linux-x64", record["run_id"]) is not None)
    # Only the exact archived 001 record predates the explicit ws field.
    digest = record["providers_sha256"]
    if digest == ORIGINAL_PROVIDERS or commit == "d4e83ea2a03598a8b3a6bf454c216a5a28052a46":
        require(digest == ORIGINAL_PROVIDERS and "ws" not in record["environment"])
        original = json.dumps(record, sort_keys=True, indent=2, allow_nan=False) + "\n"
        require(sha256(original.encode()).hexdigest() ==
                "58cbaa48e1e00a307aa50d1c86c1c73cff1c8c6a0d8bca58aecbd02da3b52bfe")
    else:
        current_provider(digest, record["environment"])
    require(set(record["assemblies_sha256"]) ==
            {"ChunkShift.dll", "ChunkShift.Repository.dll", "ChunkShift.Repository.RemoteLab.dll"})
    for d in (record["definition_sha256"], *record["assemblies_sha256"].values()):
        require(re.fullmatch(r"[0-9a-f]{64}", d) is not None)
    env = record["environment"]
    require((env["mode"], env["dotnet_processors"], env["seaweedfs"], env["miniflare"], env["workerd"]) ==
            ("Release JIT", 1, "4.60", "5.20261217.1", "1.20261217.1"))
    require(env["botocore"] == "1.45.11" and env["sdk"].startswith("11.") and
            env["node"].startswith("v24.") and env["python"].startswith("3.12."))
    require(env["weed_sha256"] == "b4734c8bd2fe437b103e814c6b55110809aab4d3582c6a8fdb8d918777e7c67a")
    require(env["workerd_sha256"] == "2fd184b4c58d85c1379668be2e3bd8531ef4ea37a455cc1c56e293974618169e")
    require(set(record["lanes"]) == set(LANES))
    control = None
    previous = start
    for name in LANES:
        lane = record["lanes"][name]
        require(lane["passed"] is True and "failure" not in lane)
        finish = datetime.fromisoformat(lane["finished_utc"])
        require(previous <= datetime.fromisoformat(lane["started_utc"]) < finish)
        previous = finish
        audit(lane)
        observed = {k: {field: v for field, v in row.items() if field != "elapsed_us"}
                    for k, row in lane["rows"].items()}
        require(control is None or observed == control)
        control = observed
    require(previous <= datetime.fromisoformat(record["finished_utc"]))


if __name__ == "__main__":
    try:
        require(len(sys.argv) == 2)
        text = Path(sys.argv[1]).read_text(encoding="utf-8")
        redacted(text)
        decision(json.loads(text))
    except Exception:
        sys.exit("Scoped provider decision rejected")
    print("Both providers passed all receipt, range and movement checks")
