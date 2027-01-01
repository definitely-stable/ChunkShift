"""Validate and summarize the local restore and authenticated range evidence."""

import argparse
from collections import defaultdict
from datetime import datetime
import gzip
import hashlib
import json
from pathlib import Path
import re
from statistics import median

import audit_ranges
import audit_restore
from audit_restore import require, table
from collect import TFMS
from collect_restore import DATASETS, ENVIRONMENT, LOCAL, REMOTE
from qualify_stack import FIFO, LAB, expected_stack


def check(directory, experiment, datasets=DATASETS):
    local = experiment == LOCAL
    manifest = json.loads((directory / "manifest.json").read_text())
    rev = manifest["revision"]
    proof = manifest["integration"]
    require(manifest["experiment"] == experiment and manifest["dirty"] is False and
            re.fullmatch("[a-f0-9]{40}", rev) and manifest["environment"] == ENVIRONMENT and
            manifest["protocol"] == LAB + "/RESTORE.md" and proof["revision"] == rev and
            proof["fifo"] == FIFO and proof["stack"] == expected_stack(rev) and
            all(proof["passed"][tfm] > 0 for tfm in TFMS), "qualification")
    expected = [(dataset, tfm) for dataset in (datasets if local else ("ranges",)) for tfm in TFMS]
    ids = set()
    prior = None
    libraries = {}
    for run, (name, tfm) in zip(manifest["runs"], expected, strict=True):
        start, finish = (datetime.fromisoformat(run[k]) for k in ("start", "finish"))
        run_id = run["id"]
        require(start < finish and (prior is None or prior <= start) and run_id not in ids and
                re.fullmatch(f"{experiment}/RUN-{start:%Y%m%d}-[0-9]{{3}}-{rev[:7]}-linux-x64", run_id) and
                run["dataset"] == name and run["tfm"] == tfm and run["runtime"].startswith(".NET " + tfm[3:] + ".")
                and run["warmups"] == 1 and run["samples"] == (6 if local else 7)
                and run["output_equivalence"] == "pass", run_id)
        prior = finish
        ids.add(run_id)
        require(libraries.setdefault(tfm, run["dll_sha256"]) == run["dll_sha256"], "binary identity")
        if local:
            require(run["corpus"] == audit_restore.FIXTURES[name.removesuffix("-p0")][0], "restore corpus")
        for field in (("raw", "trace") if local else ("raw",)):
            record = run[field]
            filename = name + (".trace" if field == "trace" else "") + ".tsv.gz"
            require(record["file"] == filename, run_id)
            path = directory / tfm / filename
            require(hashlib.sha256(path.read_bytes()).hexdigest() == record["sha256"], filename)
            with gzip.open(path) as source:
                data = source.read(1 << 20)
                require(len(data) < 1 << 20 and hashlib.sha256(data).hexdigest() == record["tsv_sha256"], filename)
    if local:
        audit_restore.audit(directory, datasets)
    else:
        audit_ranges.audit(directory)
    return {k: manifest[k] for k in ("revision", "integration", "definition_git_tree", "protocol_sha256")} | libraries


def grouped(directory, schema, datasets, fields):
    groups = defaultdict(dict)
    for tfm in TFMS:
        for name in datasets:
            rows = table(directory / tfm / f"{name}.tsv", schema)
            for row in rows:
                key = (tfm, name, *(row[f] for f in fields))
                groups[key][row.get("lane", row.get("mode")), int(row["sample"])] = row
    return groups


def summarize(group, lane, references, count, timing):
    series = [group[lane, i] for i in range(1, count + 1)]
    values = sorted(float(row[timing]) for row in series)
    result = {"min_ms": values[0], "median_ms": median(values), "p95_ms": values[-1]}
    fields = ("total_ms", "cpu_ms", "allocated", "rss", "hits", "avoided", "admitted", "reads", "stored_hash",
              "retained", "requests", "logical", "files", "ranges", "gets", "payload", "connections", "peak",
              "first_ms", "proof_ms", "proof", "cached")
    for field in fields:
        if field in series[0] and series[0][field] != "NA":
            result[field] = median(float(row[field]) for row in series)
    for reference in references:
        ratios = {}
        for field in dict.fromkeys((timing, "total_ms", "cpu_ms", "allocated", "rss", "first_ms", "payload")):
            if field in series[0]:
                ratios[field] = median(float(row[field]) / float(group[reference, i][field])
                                       for i, row in enumerate(series, 1))
        result["vs_" + reference] = ratios
    return result


def analyze(local, remote, followup=None):
    require(check(local, LOCAL) == check(remote, REMOTE), "different local and remote builds")
    result = {}
    for key, group in grouped(local, audit_restore.RESULT, DATASETS, ("suite", "readers", "phase")).items():
        result["/".join(key)] = {lane: summarize(group, lane, refs, 6, "reader_ms") for lane, refs in
                                 (("B", ""), ("F", "B"), ("D", "B"), ("W", "BFD"), ("Z", "B"), ("P", "BFZ"))}
    for key, group in grouped(remote, audit_ranges.SCHEMA, ("ranges",), ("work", "phase")).items():
        result["/".join(key)] = {
            str(mode): summarize(group, str(mode), ["-2" if mode == -1 else "0"], 7, "total_ms")
            for mode in audit_ranges.MODES}
    if followup:
        check(followup, LOCAL, ("zstd",))
        fields = ("suite", "readers", "phase")
        lanes = (("B", ""), ("F", "B"), ("D", "B"), ("W", "BFD"), ("Z", "B"), ("P", "BFZ"))
        for key, group in grouped(followup, audit_restore.RESULT, ("zstd",), fields).items():
            baseline = result["/".join(key)]
            measured = {lane: summarize(group, lane, refs, 6, "reader_ms") for lane, refs in lanes}
            for lane, row in measured.items():
                for counter in ("requests", "logical", "admitted", "hits", "retained", "avoided", "reads", "stored_hash"):
                    require(row.get(counter) == baseline[lane].get(counter), (key, lane, counter))
            result["reuse/" + "/".join(key)] = measured
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("local", type=Path)
    parser.add_argument("remote", type=Path)
    parser.add_argument("--followup", type=Path)
    args = parser.parse_args()
    print(json.dumps(analyze(args.local, args.remote, args.followup), indent=2, allow_nan=False))
