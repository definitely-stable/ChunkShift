"""Short #145 repeated reads over the exact GIX images from REPO-INDEX-006 run 001."""

import argparse
from datetime import datetime, timezone
from functools import cache
from hashlib import sha256
import json
import os
from pathlib import Path
from statistics import median
import struct
import subprocess
from tempfile import TemporaryFile

from v1_scale import DLL, REPO, fingerprint, metadata, require
from v1_segments import EXPERIMENT, PART, cost, memory, sources, token
from v1_vectors import encode

REFERENCE = REPO / "docs/research/results/data/REPO-INDEX-006-20261231-001/results.json"
REFERENCE_PIN = "3897882800d474b4f2e5d350e38a88397662004826fd35d5d27dd0f94b8531bc"
WINDOWS = {"near": (0, 1), "real": (), "edges": (0, 199), "cycle": (0, 99, 199)}
MODES = ("single", "spares")
BUDGET = 64 << 20


@cache
def reference(name):
    real = name == "real"
    workers = json.loads(REFERENCE.read_bytes())["workers"]
    item = workers["ceiling"]["result"] if real else workers["scale"]["result"]["samples"][-1]
    inv = item["inventory"]
    require(inv["keys"] == (10**6 if real else 10**8), "Input scale changed")
    return inv["catalog"], inv["bytes"] // inv["segments"], inv["bytes"]


@cache
def oracle(name, *, count=1000):
    require(0 < count <= 10_000 and (count == 1000 or name == "real"), "Unsupported query count")
    rows = []
    if name == "real":
        # The first 576 packs have 977 rows. Reconstruct only the complete
        # packs needed for the query prefix, including their physical digests.
        for p in range((count + 976) // 977):
            pack_id = sha256(f"scale-v1/ceiling/{p}".encode()).digest()
            raw = [(struct.pack("<Q", 977 * p + i), None) for i in range(977)]
            pack = encode("raw", 2, pack_id, raw)
            physical = bytes.fromhex(pack["packHex"])
            descriptor = struct.pack("<32s32sQI", pack_id, sha256(physical).digest(), len(physical), 977)
            for f in pack["frames"]:
                if len(rows) == count:
                    break
                key = bytes.fromhex(f["chunkId"])
                frame = struct.pack("<IQIIIH", f["ordinal"], f["offset"], 8, 8, int(f["crc32c"], 16), 0)
                if len(rows) % 4 == 3:
                    rows.append((key[:-1] + bytes([key[-1] ^ 1]), None))
                else:
                    rows.append((key, descriptor + frame))
    else:
        windows = WINDOWS[name]
        for i in range(1000):
            group, position = divmod(i * len(windows), 1000)
            rank = PART * windows[group] + position * (PART // 1000)
            p, ordinal = divmod(rank, 4000)
            location = struct.pack("<32s32sQIIQIIIH", token(p, 2), token(p, 3), 244168, 4000,
                                   ordinal, 64 + ordinal, 1, 1, 0x527d5351, 0)
            rows.append((token(rank, 1), None) if i % 4 == 3 else (token(rank), location))
    rows.sort()
    require(len({k for k, _ in rows}) == count and sum(v is not None for _, v in rows) == count - count // 4, "Query contract")
    keys = b"".join(k for k, _ in rows)
    witness = b"".join(k + (b"\x00" if v is None else b"\x01" + v) for k, v in rows)
    return keys, sha256(witness).hexdigest()


def audit(data):
    require(data["dirty"] is False and data["experiment"] == EXPERIMENT and data["issues"] == [145]
            and data["referenceSha256"] == fingerprint(REFERENCE) == REFERENCE_PIN, "Provenance")
    start = datetime.fromisoformat(data["startedUtc"])
    legacy = data["commit"] == "65f517d84840a08a3599d28e90017c44019fbae9"
    sequence = "002" if legacy else "003"
    require(data["runId"] == f'{EXPERIMENT}/RUN-{start:%Y%m%d}-{sequence}-{data["commit"][:7]}-linux-x64'
            and datetime.fromisoformat(data["finishedUtc"]) > start, "Run identity")
    require(sha256(json.dumps(data["sourceSha256"], sort_keys=True).encode()).hexdigest() ==
            data["definitionSha256"], "Source identity")
    require(list(data["cases"]) == list(WINDOWS), "Workloads")
    for number, (name, modes) in enumerate(data["cases"].items()):
        require(tuple(modes) == MODES[::(-1 if number % 2 else 1)], "Policy order")
        pin, size, total = reference(name)
        keys, witness = oracle(name)
        touched = len(WINDOWS[name]) or 4
        for mode, worker in modes.items():
            limit = size if mode == "single" else min(total, BUDGET)
            require(worker["keys"] == sha256(keys).hexdigest() and worker["catalog"] == pin, "Changed query or input")
            require((worker["policy"], worker["budget"], worker["maximumResidentBytes"]) ==
                    (mode, BUDGET, limit), "Changed image budget")
            require(len(worker["samples"]) == 6, "Missing calls")
            prior = worker["start"]
            memory(prior, {})
            for i, sample in enumerate(worker["samples"]):
                require(sample["round"] == i and sample["digest"] == witness, "Answer mismatch")
                expected = 0 if i and limit >= touched * size else touched
                if i and not legacy and name == "cycle" and mode == "spares":
                    expected = 2
                require((sample["opens"], sample["bytes"], sample["reused"], sample["resident"]) ==
                        (expected, expected * size, touched - expected, min(touched, limit // size) * size),
                        "Cache accounting")
                cost(sample["cost"])
                prior = check_memory(sample["memory"], prior, legacy)
            last = check_memory(worker["finish"], prior, legacy)
            if not legacy:
                require(worker["exitPeak"] > 0 and
                        worker["peakBound"] == max(last["peak"], worker["exitPeak"]), "Independent peak RSS")
            require((last["peak"] if legacy else worker["peakBound"]) <= 1 << 30, "RSS gate")
        medians = {mode: median(s["cost"]["ms"] for s in w["samples"][1:]) for mode, w in modes.items()}
        print(name, "repeat medians (ms)", medians)


def check_memory(raw, prior, legacy):
    require(raw["peak"] >= raw["rss"] > 0, "Inconsistent raw RSS")
    # Keep every OS sample. Never let a later lower reading erase the
    # highest observed RSS. The original run deliberately fails its old rule.
    observation = raw if legacy else dict(raw, peak=max(raw["peak"], prior["peak"]))
    memory(observation, prior)
    return observation


def worker_sample(directory, pin, query, mode):
    # wait4 returns the exit high-water mark for this specific Linux PID.
    with TemporaryFile() as output:
        with subprocess.Popen(["dotnet", DLL, "index-reuse", directory, pin, query, mode],
                              stdout=output, cwd=REPO, env={**os.environ, "DOTNET_TieredCompilation": "0"}) as proc:
            _, status, usage = os.wait4(proc.pid, 0)
            proc.returncode = os.waitstatus_to_exitcode(status)
            require(proc.returncode == 0, "Replay worker failed")
        output.seek(0)
        data = json.load(output)
    data["exitPeak"] = 1024 * usage.ru_maxrss
    readings = [data["start"], data["finish"], *(s["memory"] for s in data["samples"])]
    data["peakBound"] = max(data["exitPeak"], *(m["peak"] for m in readings), *(m["rss"] for m in readings))
    return data


def run(root, images):
    root.mkdir(exist_ok=False, parents=True)
    data = metadata(EXPERIMENT, "003", [145], sources() + [
        "V1SegmentReuse.cs", "v1_segment_reuse.py", "V1-SEGMENT-REUSE.md", "v1_vectors.py"])
    require(not data["dirty"] and not root.is_relative_to(REPO), "Start clean and write outside Git")
    require(fingerprint(REFERENCE) == REFERENCE_PIN, "Unexpected input manifest")
    data.update(referenceSha256=REFERENCE_PIN, cases={})
    for i, name in enumerate(WINDOWS):
        directory = images / ("ceiling" if name == "real" else "scale")
        pin, _, _ = reference(name)
        keys, _ = oracle(name)
        query = root / (name + ".keys")
        query.write_bytes(keys)
        modes = data["cases"][name] = {}
        for mode in MODES[::(-1 if i % 2 else 1)]:
            modes[mode] = worker_sample(directory, pin, query, mode)
        print(name, "complete", flush=True)
    data["finishedUtc"] = datetime.now(timezone.utc).isoformat()
    (root / "results.json").write_text(json.dumps(data, indent=2) + "\n")
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    selector = parser.add_mutually_exclusive_group(required=True)
    selector.add_argument("--audit", action="store_true")
    selector.add_argument("--images", type=Path, help="directory generated by v1_segments.py")
    args = parser.parse_args()
    saved = (json.loads((args.directory / "results.json").read_bytes()) if args.audit else
             run(args.directory.resolve(), args.images.resolve()))
    audit(saved)
    print(saved["runId"], "replay audit passed")
