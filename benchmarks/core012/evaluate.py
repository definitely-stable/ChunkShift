"""Fail closed on missing pairs or changed semantics. Evaluate one job, never pool hosts."""
import argparse
from collections import defaultdict
from functools import lru_cache
import json
import math
from pathlib import Path
import random
from statistics import median

import matrix
from hosts import sha, write, require


@lru_cache(maxsize=8)
def draws(n):
    rng = random.Random(20261230)
    return [rng.choices(range(n), k=n) for _ in range(10_000)]


def interval(values):
    require(len(values) >= 10 and all(map(math.isfinite, values)), "invalid paired observations")
    boot = sorted(median(values[i] for i in draw) for draw in draws(len(values)))
    return {"median": median(values), "lo": boot[249], "hi": boot[9749]}


def lane(rows):
    metrics = {}
    for key in ("secondsPerOp", "wall", "cpu", "gibPerSecond", "opsPerSecond", "cpuPerGiB",
                "wallPerGiB", "bytesPerOp", "allocated", "gen0", "gen1", "gen2",
                "lastGcLoh", "firstUs", "rssBefore", "rssEnd", "peak", "idle", "startupSeconds"):
        values = [r[key] for r in rows if r[key] is not None]
        if values:
            metrics[key] = {"p50": median(values), "p95": sorted(values)[math.ceil(.95 * len(values)) - 1],
                            "n": len(values)}
    return metrics


def finite(value):
    return type(value) in (float, int) and math.isfinite(value)


def fingerprint(row):
    # The methods under comparison can deliberately use different checking
    # modes. They must all validate the same ordered input and physical data.
    detail = row["detail"]
    return tuple(row[k] for k in ("bytes", "chunks", "count", "output", "shortSessions",
                                  "emptySessions", "semantic")) + tuple(detail.get(k) for k in (
        "ReusedBytes", "ReusedChunks", "MissingBytes", "MissingChunks", "UniqueMissingChunks",
        "UniqueMissingBytes", "ContentLength", "patchBytes", "patchDigest"))


def verify(spec, pairs):
    require(spec["n"] >= 10 and len(pairs) == spec["count"], "missing observations")
    groups = defaultdict(lambda: defaultdict(list))
    for job, actual in zip(matrix.schedule(spec), pairs, strict=True):
        require(actual["job"] == job, "unpaired block, case or order")
        row = actual["data"]
        require(row["work"] == job["work"] and row["suite"] == job["suite"]
                and row["repeat"] == job["repeat"] and row["kind"] == "sample", "wrong endpoint")
        for key in ("wall", "cpu", "secondsPerOp", "peak", "idle", "rssBefore", "rssEnd",
                    "opsPerSecond", "bytesPerOp", "allocated", "startupSeconds", "idleSeconds"):
            require(finite(row[key]) and row[key] > 0, f"invalid {key}")
        require(row["idleSeconds"] >= 0.99, "idle window is short")
        require(all(finite(row[k]) and row[k] >= 0 for k in
                    ("gen0", "gen1", "gen2", "bytes", "output", "chunks", "gibPerSecond")), "invalid totals")
        require(row["semantic"] and len(bytes.fromhex(row["semantic"])) == 32, "invalid witness")
        count = job["repeat"] * (2048 if job["work"] == "create-tree" else
                                 8 if job["work"].endswith("-eight") else 1)
        require(row["count"] == count, "short operation count")
        for field, measured in (("secondsPerOp", row["wall"] / count),
                                ("opsPerSecond", count / row["wall"]),
                                ("gibPerSecond", row["bytes"] / (1 << 30) / row["wall"]),
                                ("bytesPerOp", row["allocated"] / count)):
            require(math.isclose(row[field], measured, rel_tol=1e-10), f"inconsistent {field}")
        if row["bytes"] > 0:
            gib = row["bytes"] / (1 << 30)
            require(math.isclose(row["cpuPerGiB"], row["cpu"] / gib, rel_tol=1e-10) and
                    math.isclose(row["wallPerGiB"], row["wall"] / gib, rel_tol=1e-10), "invalid rate")
        else:
            require(job["work"].endswith("-empty"), "no bytes processed")
        if job["work"].startswith(("create-", "reader-", "make-", "scan-")) and job["work"] != "scan-empty":
            require(row["firstCount"] == count and finite(row["firstUs"]) and
                    row["firstUs"] > 0, "missing first delivery")
        groups[job["case"], job["suite"]][job["arm"]].append(row)
    for key, group in groups.items():
        require(all(len(r) == spec["n"] for r in group.values()), f"unpaired sample: {key}")
        require(len({fingerprint(row) for values in group.values() for row in values}) == 1,
                f"incomparable semantics or output: {key}")
    return groups


def compare(first, second):
    pairs = list(zip(first, second, strict=True))
    costs = {key: interval([b[key] / a[key] for a, b in pairs])
             for key in ("wall", "cpu", "startupSeconds")}
    if all(a["firstUs"] and b["firstUs"] for a, b in pairs):
        costs["firstUs"] = interval([b["firstUs"] / a["firstUs"] for a, b in pairs])
    saved = interval([a["bytesPerOp"] - b["bytesPerOp"] for a, b in pairs])
    idle = interval([b["idle"] - a["idle"] for a, b in pairs])
    peak = interval([b["peak"] - a["peak"] for a, b in pairs])
    speed = interval([a["wall"] / b["wall"] for a, b in pairs])
    guard = costs["wall"]["hi"] <= 1.05 and costs["cpu"]["hi"] <= 1.05
    return {"n": len(pairs), "speed": speed, "cost": costs, "saved": saved, "idleDelta": idle,
            "peakDelta": peak, "speedPass": speed["median"] >= 1.05 and speed["lo"] > 1,
            "costPass": guard, "idlePass": idle["hi"] <= (8 << 20), "allocationPass": saved["lo"] >= 131072}


def evaluate(spec, rows):
    groups = verify(spec, rows)
    results = []
    for case in matrix.definitions(spec["group"], spec["tfm"], spec["selected"]):
        for suite in case.suites:
            arms = groups[case.name, suite]
            sample = next(iter(arms.values()))[0]
            record = {"case": case.name, "suite": suite,
                      "common": {k: sample[k] for k in ("bytes", "chunks", "count", "output", "shortSessions",
                                                        "emptySessions", "semantic")},
                      "lanes": {name: lane(data) for name, data in arms.items()},
                      "comparisons": {f"{a}/{b}": compare(arms[a], arms[b]) for a, b in case.comparisons}}
            if spec["group"] == "scanner":
                record["interaction"] = interval([
                    (ns["wall"] / na["wall"]) / (os["wall"] / oa["wall"])
                    for os, oa, ns, na in zip(*(arms[k] for k in ("os", "oa", "ns", "na")), strict=True)])
            results.append(record)
    return results


def read_job(path):
    spec = json.loads((path / "spec.json").read_bytes())
    seal = json.loads((path / "complete.json").read_bytes())
    require(sha(path / "samples.jsonl") == seal["sha256"] and sha(path / "spec.json") == seal["spec"]
            and spec["count"] == seal["count"], "run digests changed")
    for filename in ("matrix.py", "evaluate.py"):
        require(spec["scripts"][filename] == sha(Path(__file__).with_name(filename)),
                "use the recorded analysis version")
    rows = [json.loads(row) for row in (path / "samples.jsonl").read_bytes().splitlines()]
    return spec, rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path, nargs="+")
    for run in parser.parse_args().runs:
        spec, rows = read_job(run)
        results = evaluate(spec, rows)
        write(run / "summary.json", results)
        for group in results:
            for label, metrics in group["comparisons"].items():
                s = metrics["speed"]
                print(run.name, group["case"], group["suite"], label,
                      f'{s["median"]:.3f} [{s["lo"]:.3f}, {s["hi"]:.3f}]',
                      "speed", metrics["speedPass"], "cost", metrics["costPass"],
                      "saved", round(metrics["saved"]["lo"]), "idle", metrics["idlePass"])
