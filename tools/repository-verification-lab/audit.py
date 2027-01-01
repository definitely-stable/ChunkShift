"""Check the REPO-VERIFY-002 run matrix, independently replay FIFO, print paired results."""

import argparse
from collections import defaultdict, deque
import csv
from datetime import datetime
import hashlib
from itertools import product
import json
import math
from pathlib import Path
import re
from statistics import median

from qualify_stack import expected_stack

EXPERIMENT = "REPO-VERIFY-002"
ORDERS = ("BDC", "CDB", "DCB", "BCD", "CBD", "DBC")
PHASES = ("open", "first", "hot", "mixed")
SUITES = ("sha256", "blake3")
TFMS = ("net10.0", "net11.0")
SIZE = 65536


def require(condition, context):
    if not condition:
        raise ValueError(f"Evidence mismatch: {context}")


def replay(count, lane, lengths, raw):
    queues = [deque(maxlen=16) for _ in range(count)]
    physical = 168 + (68 if raw else 60) * 64 + sum(lengths)
    result = {}
    for phase in PHASES:
        requests = hits = stored = 0
        for worker, queue in enumerate(queues):
            state = 139 + worker + (100 if phase == "mixed" else 0)
            for i in range({"open": 0, "first": 64, "hot": 384, "mixed": 128}[phase]):
                state = (state * 1664525 + 1013904223) % 2**32
                ordinal = i if phase == "first" else 48 + state // 2**28 if phase == "hot" else state // 2**26
                requests += 1
                stored += lengths[ordinal]
                if lane == "C":
                    if ordinal in queue:
                        hits += 1
                    else:
                        queue.append(ordinal)
        charged = sum(lengths[i] + (0 if raw else SIZE) for queue in queues for i in queue)
        require(charged <= count * 2**21, "per-reader payload budget")
        result[phase] = dict(requests=requests, logical_bytes=requests * SIZE, hits=hits,
                             verified_bytes=(requests - hits) * SIZE, avoided_bytes=hits * SIZE,
                             retained_bytes=charged, entries=sum(map(len, queues)), physical_bytes=physical,
                             pack_read_bytes=physical * count if phase == "open" else stored)
    return result


def check_reads(run, rows, groups, corpora):
    mode = run["mode"]
    require(set(run["frame_lengths"]) == set(SUITES), mode)
    for suite, sizes in run["frame_lengths"].items():
        require(len(sizes) == 64 and all(n == SIZE if mode == "raw" else 0 < n < SIZE for n in sizes), suite)
    seen = set()
    packs = defaultdict(set)
    predictions = {}
    for row in rows:
        suite, n, sample = row["suite"], int(row["readers"]), int(row["sample"])
        lane, phase, position = row["lane"], row["phase"], int(row["position"])
        key = suite, n, sample, lane, phase
        require(row["format"] == mode and key not in seen and 1 <= position <= 3 and
                1 <= sample <= 6 and ORDERS[sample - 1][position - 1] == lane, key)
        seen.add(key)
        for column in ("wall_ms", "cpu_ms", "alloc_bytes", "rss_bytes"):
            value = float(row[column])
            require(math.isfinite(value) and value > 0, (key, column))
        require((int(row["live_bytes"]) > 0) == (phase == "mixed"), key)
        for column in ("corpus_sha256", "pack_sha256"):
            require(re.fullmatch(r"[a-f0-9]{64}", row[column]), (column, key))
        corpora[mode].add(row["corpus_sha256"])
        packs[suite].add(row["pack_sha256"])
        if (suite, n, lane) not in predictions:
            require(n in (1, 4), n)
            predictions[suite, n, lane] = replay(n, lane, run["frame_lengths"][suite], mode == "raw")
        for field, expected in predictions[suite, n, lane][phase].items():
            require(int(row[field]) == expected, (key, field, row[field], expected))
        groups[mode, suite, n, run["tfm"]][sample, lane, phase] = row
    require(all(len(s) == 1 for s in packs.values()), "multiple files per fixture")
    require(seen == set(product(SUITES, [1, 4], range(1, 7), "BDC", PHASES)), "reader matrix")


def check_ordinals(rows):
    seen = set()
    structures = ("bitmap", "hashset", "block-bitmap")
    for row in rows:
        key = int(row["sample"]), row["workload"], row["structure"]
        expected = 128 if row["workload"] == "sparse" else 750000
        require(key not in seen and int(row["frames"]) == int(row["probes"]) == 1_000_000 and
                int(row["hits"]) == int(row["touched"]) == expected, key)
        size = int(row["structure_bytes"])
        require(0 < size <= int(row["allocated_bytes"]) and
                abs(size / expected - float(row["bytes_per_touched"])) < .00051, key)
        require(all(0 < float(row[c]) < math.inf for c in ("insert_ns", "lookup_ns")), key)
        seen.add(key)
    require(seen == set(product(range(1, 6), ("sparse", "dense"), structures)), "ordinal matrix")


def load(out):
    manifest = json.loads((out / "manifest.json").read_text())
    require(manifest["experiment"] == EXPERIMENT and not manifest["dirty"] and
            re.fullmatch("[a-f0-9]{40}", manifest["revision"]), "candidate")
    proof = manifest["integration"]
    require(proof["revision"] == manifest["revision"] and proof["stack"] == expected_stack(manifest["revision"]) and
            all(proof["passed"][tfm] > 0 for tfm in TFMS), "qualification")
    groups, corpora, ordinal = defaultdict(dict), defaultdict(set), {}
    runs, ids = set(), set()
    previous = None
    for run in manifest["runs"]:
        mode, tfm = run["mode"], run["tfm"]
        start, finish = (datetime.fromisoformat(run[key]) for key in ("start", "finish"))
        name = f"{mode}-{tfm}.tsv"
        prefix = f"{EXPERIMENT}/RUN-{start:%Y%m%d}-"
        suffix = "-" + manifest["revision"][:7] + "-linux-x64"
        require(run["id"] not in ids and re.fullmatch(prefix + r"\d{3}" + suffix, run["id"]) and
                run["raw"] == name and (mode, tfm) not in runs and start < finish and
                (previous is None or start >= previous), run["id"])
        require(mode in ("raw", "zstd", "ordinals") and tfm in TFMS and
                run["runtime"].startswith(".NET " + tfm[3:] + ".") and run["runtime"].endswith(" X64") and
                run["output_equivalence"] == "pass", name)
        previous = finish
        ids.add(run["id"])
        runs.add((mode, tfm))
        path = out / name
        require(hashlib.sha256(path.read_bytes()).hexdigest() == run["raw_sha256"], name)
        with path.open(newline="") as stream:
            rows = list(csv.DictReader(stream, delimiter="\t"))
        if mode == "ordinals":
            check_ordinals(rows)
            ordinal[tfm] = rows
        else:
            check_reads(run, rows, groups, corpora)
    require(len(runs) == 6 and len(groups) == 16 and all(len(s) == 1 for s in corpora.values()), "coverage")
    return groups, ordinal


def samples(group, lane, phases, field):
    return [sum(float(group[i, lane, phase][field]) for phase in phases) for i in range(1, 7)]


def ratio(group, control, phases, field):
    return median(a / b for a, b in zip(samples(group, "C", phases, field),
                                         samples(group, control, phases, field), strict=True))


def summarize(out):
    groups, indicators = load(out)
    print("Validated 6 RunIds, 1,152 reader rows and 60 ordinal rows.")
    print("format suite readers runtime hot-wall-C/B hot-CPU-C/B hot-wall-C/D hot-CPU-C/D "
          "cold-wall-C/B cold-alloc-C/B mixed-wall-C/B")
    eligible = defaultdict(list)
    for (mode, suite, n, tfm), group in sorted(groups.items()):
        hot = [ratio(group, control, ["hot"], field)
               for control in "BD" for field in ("wall_ms", "cpu_ms")]
        eligible[mode, suite].append(max(hot) <= .90)
        cold = [ratio(group, "B", ["open", "first"], field) for field in ("wall_ms", "alloc_bytes")]
        mixed = ratio(group, "B", ["mixed"], "wall_ms")
        print(mode, suite, n, tfm, *(f"{value:.4f}" for value in [*hot, *cold, mixed]))
    for key, checks in sorted(eligible.items()):
        print(*key, "hot", "ADOPT opt-in" if all(checks) else "DEFER")
    for tfm, rows in indicators.items():
        sizes = defaultdict(list)
        for row in rows:
            sizes[row["workload"], row["structure"]].append(int(row["structure_bytes"]))
        for key in sorted(sizes):
            print(tfm, *key, "median structure bytes", median(sizes[key]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    summarize(parser.parse_args().data)
