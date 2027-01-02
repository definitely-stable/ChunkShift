"""Verify the frozen 10M preparation ledger, optionally with its private packs.

Linux stdlib only. No worker, index, publication, resume or repository writes.
Only --private enables pack reads. Never open a path taken from a receipt.
"""

import argparse
from array import array
from datetime import datetime
import gzip
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import re
import stat
from struct import pack
import sys


HERE = Path(__file__).resolve().parent
REV = "1fbc92437f3a7663143deaee46372e3fa6c9776b"
BUILD = "d1b18152871c473de857a3926ba2c0c8ced4d954"
ARCHIVE = "c1d5ba5052b24f3fbde80e042f701ca695572c6fd5fb32b0843722835c264f22"
SIZING = "0ca653d32c3f47f1e065e338e0f606c7be45889f7c5c57c18649b66cc544acf2"
PLAN = "5270eb105dd418f2f35a69c7a6e374c36907228944d8fad868187cae858fc7fe"
CODE = "3423dda0831173c184528348ceb822776b5c73bfe9869d0275638b2f9dd138d2"
N = 10_000_000
CAPACITY = 50_000
BASE = N - 2048
# Cohort ends are pack counts, excluding failed resource admissions.
ENDS = (0, *range(20, 181, 20), 201, 202)
RUNS = (*range(11, 20), 22, 23, 24, 25)
# Cumulative process observations. Never add within a run.
REJECTED = {19: [3, 3], 22: [4, 5]}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(text):
    return sha256(text.encode("ascii")).hexdigest()


def read(path, size):
    info = path.lstat()
    require(
        stat.S_ISREG(info.st_mode) and info.st_size == size,
        "unexpected file type or size",
    )
    with path.open("rb") as stream:
        raw = stream.read(size + 1)
    require(len(raw) == size, "changed extent")
    return raw


def bundle():
    raw = read(HERE / "cohorts.json.gz", 60118)
    require(sha256(raw).hexdigest() == ARCHIVE, "archive digest")
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as stream:
        plain = stream.read(590214)
    require(len(plain) == 590213, "archive extent")
    return json.loads(plain)


def shapes():
    """Fixture coordinates in ingest order, independently of any header."""
    first = 0
    for i in range(202):
        distinct = min(BASE - first, CAPACITY) if first < BASE else 1024
        frames = distinct + int(i == 201)
        identity = sha256(f"scale-v1/physical-{N}-{CAPACITY}/{i}".encode("ascii")).digest()
        yield identity, first, distinct, frames
        first += distinct


def observe(samples):
    times = [datetime.fromisoformat(s["utc"]) for s in samples]
    require(times == sorted(times), "sample order")
    for s in samples:
        require(
            s["repo"][0] >= 3_100_000_000 and s["scratch"][0] >= 1_250_000_000,
            "disk floor",
        )
        require(min(s["repo"][1], s["scratch"][1]) > 10000, "inode floor")
        require(int(s["memory.max"]) - int(s["memory.current"]) > 3 << 30, "memory headroom")
        require(s["memory.swap.current"] == "0", "swap")
    return times[0], times[-1]


def verify_gate(number, run, worker, verified, estimate):
    phases = worker["phases"]
    first = number == 11
    require(
        [p["phase"] for p in phases] == (["create"] if first else ["resume", "create"]),
        "phases",
    )
    require(run["rc"] == 0 and worker["stage"] == "prepare", "unexpected process or stage")
    require(
        all(
            p["generation"] is None
            and p["catalog"] is None
            and p["root"] is None
            and p["segmentImageBytes"] == p["segmentParsedBytes"] == 0
            for p in phases
        ),
        "unexpected generation",
    )
    require(
        worker["peakSortBytes"]
        == worker["peakSortFiles"]
        == worker["peakStagedIndexBytes"]
        == worker["peakSimultaneousSortAndIndexTempBytes"]
        == 0,
        "unexpected index",
    )
    require(0 < worker["elapsedMs"] <= 1000 * run["elapsed"], "worker wall")
    require(run["elapsed"] < worker["seconds"] == estimate["proposedWall"], "wall budget")
    require(0 < worker["peakRss"] < 1 << 30 and run["childrenPeakKiB"] < 1 << 20, "RSS")
    require(all(0 < p["peak"] < 1 << 30 for p in phases), "phase peak")
    require(
        0 < verified["peakKiB"] < 128 << 10 and min(verified["cpu"], verified["seconds"]) > 0,
        "decoder record",
    )
    if first:
        # The driver collected aggregate child faults (including git and plan)
        # and a worker interval. It never obtained a per-child CPU delta.
        require(
            "cpu" not in run and run["childrenMajorFaults"] == 2,
            "first collector scope",
        )
        require(phases[0]["cpuMs"] / 1000 < estimate["nominalCpu"], "creation CPU")
    else:
        require(0 < run["cpu"] < estimate["nominalCpu"], "child CPU")
    samples = [run["before"], *run["trace"], run["after"]]
    require(
        run["maxFilesSampled"] == max(s.get("fd", 0) for s in run["trace"]),
        "descriptor sample",
    )
    times = observe(samples)
    major = [p["faults"]["major"] for p in phases]
    require(major == REJECTED.get(number, [0] * len(phases)), "cumulative fault samples")
    if not first:
        require(run["childrenMajorFaults"] == major[-1], "worker fault delta")
    return major[-1] == 0, times, len(samples)


def verify_ledger(record):
    require(record["schema"] == "prepare-10m-v1", "schema")
    require(
        digest(record["sizing"]) == SIZING and digest(record["checkPlan"]) == PLAN,
        "plans",
    )
    require(digest(record["codePins"]) == CODE, "runtime inventory")
    inventory = json.loads(record["codePins"])
    require(len(inventory) == 203, "runtime file count")
    require(
        set(record["rejectionReceiptsSha256"]) == {f"{i:03}" for i in REJECTED}, "rejection roster"
    )
    rows = record["raw"]
    ids = {f"{i:03}" for i in RUNS}
    require(
        set(rows)
        == {
            "run.json",
            "worker.json",
            "worker.err",
            "verification.json",
            "receipt.json",
            "receipt-fields.json",
        },
        "raw fields",
    )
    for key, values in rows.items():
        required = ids - {"011"} if key == "receipt-fields.json" else ids
        require(set(values) == required, "attempt roster")
    sizing = json.loads(record["sizing"])["execution"]
    budget = json.loads(record["checkPlan"])
    profile = list(shapes())
    group = total_samples = 0
    previous = "start"
    prefix = []
    accepted = []
    logical = {}
    receipt_nine = last_end = directory = None

    for number in RUNS:
        key = f"{number:03}"
        run = json.loads(rows["run.json"][key])
        worker = json.loads(rows["worker.json"][key])
        verified = json.loads(rows["verification.json"][key])
        text = rows["receipt.json"][key]
        receipt = json.loads(text)
        estimate = sizing[group]
        left, right = ENDS[group], ENDS[group + 1]
        frames = sum(item[3] for item in profile[left:right])
        existing = sum(168 + 64 * item[3] for item in profile[:left])
        target = "publish" if right == 202 else "prepare"
        require(
            run["run"] == f"REPO-PUBLISH-005/RUN-20270101-{key}-{REV[:7]}-linux-x64",
            "RunId",
        )
        require((run["rev"], run["build"]) == (REV, BUILD), "source revision")
        require(run["reportSha256"] == digest(rows["worker.json"][key]), "worker report")
        require(run["errorsSha256"] == digest(rows["worker.err"][key]), "worker stderr")
        require(
            worker["budget"] == budget and run["plan"] == (budget if not group else estimate),
            "profile",
        )
        require(
            (
                worker["runtime"],
                worker["architecture"],
                worker["processors"],
                worker["crcBackend"],
            )
            == ("10.0.16", "X64", 1, "sse42-x64"),
            "worker runtime",
        )
        require(
            estimate["name"] == f"prepare-{group + 1}" and estimate["recheckBytes"] == existing,
            "resume",
        )
        require(estimate["physicalFrames"] == frames, "frame budget")
        detail = dict(firstPack=left, frames=frames, packs=right - left)
        require(
            worker["phases"][-1]["detail"] == detail and worker["prepared"] == right,
            "cohort shape",
        )
        require(
            (verified["frames"], verified["packs"]) == (frames, right - left),
            "decoder coverage",
        )
        require(
            worker["prior"] == previous and worker["checkpoint"] == digest(text),
            "checkpoint link",
        )
        require(
            worker["next"] == target and not worker["queries"] and worker["restoredBytes"] == 0,
            "stage",
        )
        require(
            worker["projection"] is None and worker["sha256"] is None,
            "unexpected verification stage",
        )
        require(
            worker["retainedFileBytes"]
            == existing + 64 * frames + 168 * (right - left) + len(text),
            "retained bytes",
        )
        packs = receipt["Packs"]
        require(packs[:left] == prefix and len(packs) == right, "pack prefix")
        require(all(re.fullmatch(r"[a-f0-9]{64}", item) for item in packs), "digest syntax")
        if not group:
            directory = receipt["Directory"]
            require(len(run["hashes"]) == 5, "assembly inventory")
            common = set(inventory) & run["hashes"].keys()
            require(
                len(common) == 3 and all(inventory[k] == run["hashes"][k] for k in common),
                "shared DLLs",
            )
        else:
            fields = json.loads(rows["receipt-fields.json"][key])
            require(
                fields == dict(digests=packs, prior=previous, checkpoint=digest(text)),
                "receipt extract",
            )
        require(
            receipt
            == dict(
                Directory=directory,
                Distinct=N,
                Capacity=CAPACITY,
                Accelerated=True,
                Next=target,
                Packs=packs,
                Generations=[],
                Projection=None,
                Digest=None,
            ),
            "state",
        )
        require(
            logical.setdefault(group, verified["logicalSha256"]) == verified["logicalSha256"],
            "different logical content on retry",
        )
        if group == 8:
            if receipt_nine is None:
                receipt_nine = text
            require(text == receipt_nine, "different ninth receipt")
        passed, (start, end), samples = verify_gate(number, run, worker, verified, estimate)
        require(last_end is None or start >= last_end, "overlapping workers")
        last_end = end
        total_samples += samples
        if not passed:
            pins = record["rejectionReceiptsSha256"][key]
            require(
                pins
                == {
                    name: digest(text)
                    for name in (
                        "receipt.json",
                        "snapshot/receipt.json",
                        "private/.physical.json",
                    )
                },
                "failed snapshots",
            )
            continue
        group += 1
        previous, prefix = digest(text), packs
        accepted.append(key)

    require(
        group == 11 and len(set(prefix)) == 202 and len(logical) == 11,
        "incomplete preparation",
    )
    return (
        dict(
            accepted=accepted,
            rejected=sorted(record["rejectionReceiptsSha256"]),
            samples=total_samples,
            checkpoint=previous,
            next=target,
        ),
        prefix,
        logical,
    )


def check_inventory(directory, profile, receipt):
    # Trusted quiescent lab directory. Reject links and extra entries without
    # materialising a potentially unbounded filesystem listing.
    require(stat.S_ISDIR(directory.lstat().st_mode), "expected private directory")
    expected = {identity.hex() + ".pack" for identity, *_ in profile}
    expected.update((".physical.lock", ".physical.json"))
    with os.scandir(directory) as entries:
        for entry in entries:
            require(
                entry.name in expected and entry.is_file(follow_symlinks=False),
                "inventory",
            )
            expected.remove(entry.name)
    require(not expected, "missing entry")
    require(read(directory / ".physical.lock", 0) == b"", "lock")
    require(read(directory / ".physical.json", len(receipt)) == receipt, "terminal receipt")


def check_image(raw, identity, digest_hex, body, frames):
    # Match the entire image to its previously decoded byte pin. This pass
    # rechecks every fixture body directly and uses the pin for Fixed24,
    # HashIndex and the checksums already checked in the cohort decoder.
    require(sha256(raw).hexdigest() == digest_hex, "wrong pack SHA-256")
    require(raw[:64] == pack("<8sHHHH32s16x", b"CSHPACK1", 1, 64, 2, 0, identity), "header")
    end = 64 + len(body)
    actual = memoryview(raw)[64:end]
    require(actual == body, "unexpected logical bytes")
    require(raw[end : 64 + 4 * frames] == bytes(4 * frames - len(body)), "duplicate zero")
    return actual


def replay(record, private=None):
    summary, pins, logical = verify_ledger(record)
    profile = list(shapes())
    receipt = record["raw"]["receipt.json"]["025"].encode("ascii")
    if private is not None:
        check_inventory(private, profile, receipt)

    descriptors, whole, physical = sha256(), sha256(), sha256()
    size = distinct = locations = 0
    for group, (left, right) in enumerate(zip(ENDS, ENDS[1:])):
        block = sha256()
        for ordinal in range(left, right):
            identity, first, count, frames = profile[ordinal]
            require(first == distinct and frames - count == int(ordinal == 201), "shape")
            length = 168 + 64 * frames
            descriptors.update(
                identity + bytes.fromhex(pins[ordinal]) + pack("<QI", length, frames)
            )
            values = array("I", range(first, first + count))
            require(values.itemsize == 4, "expected 32-bit unsigned int")
            if sys.byteorder == "big":
                values.byteswap()
            body = values.tobytes()
            if private is not None:
                raw = read(private / (identity.hex() + ".pack"), length)
                body = check_image(raw, identity, pins[ordinal], body, frames)
                physical.update(raw)
                del raw
            whole.update(body)
            block.update(body)
            del body
            size += length
            distinct += count
            locations += frames
        require(block.hexdigest() == logical[group], "cohort logical SHA-256")

    require((size, distinct, locations) == (640034000, N, N + 1), "totals")
    summary.update(
        packs=len(pins),
        frames=locations,
        packBytes=size,
        distinct=distinct,
        descriptorsSha256=descriptors.hexdigest(),
        logicalSha256=whole.hexdigest(),
    )
    if private is not None:
        check_inventory(private, profile, receipt)
        summary.update(packStreamSha256=physical.hexdigest())
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private", type=Path, help="quiescent captured preparation directory")
    print(json.dumps(replay(bundle(), parser.parse_args().private), indent=2, sort_keys=True))
