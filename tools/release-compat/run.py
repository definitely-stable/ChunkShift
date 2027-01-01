#!/usr/bin/env python3
"""Compare packed releases as producers and consumers with Python 3.14."""
import argparse
import collections
import filecmp
import itertools
import json
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import time

from inputs import decode, forward_apply, prepare
from packages import BASELINE, REPO, SOURCE, TFMS, build, check_runtime, dotnet, require, sha, write

SUITES = ("chunkshift.blake3-256.v1", "chunkshift.sha256.v1")


def control_names():
    cases = {f"{base}-{source}-{fault}"
             for base in ("base-a", "base-a-blake3")
             for source in ("base", "both", "payload")
             for fault in ("valid", "length", "before-tail", "crc", "digest")}
    cases.update(f"{base}-base-missing-base" for base in ("base-a", "base-a-blake3"))
    cases.update(f"{suite}-{fault}" for suite in SUITES
                 for fault in ("payload-crc", "payload-hash", "recut"))
    return cases


def check_apply(observed, targets):
    names = control_names()
    names.update(f"{suite}/{stem}.{mode}.csp" for suite in SUITES for stem in targets
                 for mode in ("self", "delta"))
    names.update(f"{suite}/mixed.delta.csp/{fault}" for suite in SUITES for fault in
                 ("missing-base", "wrong-base", "interrupt-1-True", "interrupt-5-True", "interrupt-5-False"))
    expected = {(name, exists) for name in names for exists in (False, True)}
    actual = {(row["name"], row["exists"]) for row in observed}
    require(len(observed) == len(expected) and actual == expected, "missing or duplicate Apply verdict")


def run(root, inputs, tfm, binary, expected, mode, artifacts, label):
    path = root / f"{label}-{tfm}.jsonl"
    dotnet(path, binary, mode, inputs, artifacts)
    rows = collections.defaultdict(list)
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        rows[row["kind"]].append(row)
    runtime, = rows.pop("runtime")
    check_runtime(tfm, binary, runtime, expected)
    names = {path.stem for path in inputs.glob("*.bin")}
    stems = {name.removesuffix("-target") for name in names if name.endswith("-target")}
    check_inventory(rows, names, stems, tfm, mode)
    return dict(rows)


def check_inventory(rows, names, stems, tfm, mode):
    def exact(kind, field, values):
        actual = [(row["suite"], row[field]) for row in rows[kind]]
        expected = set(itertools.product(SUITES, values))
        require(len(actual) == len(expected) and set(actual) == expected, f"missing or duplicate {kind}")

    required = {"scan", "manifest", "boundary"}
    exact("scan", "name", names)
    exact("manifest", "file", [f"{name}{suffix}" for name in names for suffix in (".csm", ".indexed.csm")])
    exact("boundary", "failure", ["Content"])
    require(all(row["IsValid"] for row in rows["boundary"]), "structurally invalid boundary control")
    if tfm != "net8.0":
        required.add("plan")
        exact("plan", "stem", stems)
        if mode == "produce":
            required.add("physical")
            exact("physical", "file", [f"{stem}.{kind}.csp" for stem in stems for kind in ("self", "delta")])
        else:
            required.add("apply")
            check_apply(rows["apply"], stems)
    require(set(rows) == required, "unexpected verdict rows")



def verify_csm(folder, rows, digests):
    ordered = {}
    files = {}
    for scan in rows["scan"]:
        name = scan["name"]
        require(scan["sha256"] == digests[name + ".bin"], f"scanner did not reconstruct {name}")
        records = []
        offset = 0
        for record in scan["records"]:
            require(record["Offset"] == offset and record["Length"] > 0, f"{name} boundary")
            records.append((bytes.fromhex(record["id"]), record["Length"]))
            offset += record["Length"]
        ordered[scan["suite"], name] = records

    for manifest in rows["manifest"]:
        key = manifest["suite"] + "/" + manifest["file"]
        path = folder / key
        records = []
        result = decode.csm.decode(path.read_bytes(), records)
        require(result["outcome"] == "valid", f"independent CSM validation: {key}: {result}")
        for field in ("manifestId", "fileDigest", "physicalLength", "contentLength",
                      "chunkCount", "cblkCount", "hasBidx"):
            require(result[field] == manifest[field], f"{key} {field}")
        require(result["hashSuite"] == manifest["suite"] and result["profileId"] == manifest["profile"]
                and manifest["fingerprint"] == decode.csm.REGISTERED_PROFILES[manifest["profile"].encode()].hex(),
                f"{key} suite or profile")
        name = manifest["file"].removesuffix(".csm").removesuffix(".indexed")
        require(records == ordered[manifest["suite"], name], f"{key} scanner vs independent decode")
        files[key] = sha(path)
    require(len(files) == len(rows["manifest"]) == 2 * len(ordered), "duplicate manifest rows")

    for plan in rows.get("plan", []):
        suite, stem = plan["suite"], plan["stem"]
        base = set(ordered[suite, stem + "-base"])
        target = ordered[suite, stem + "-target"]
        missing = [pair for pair in target if pair not in base]
        for field, chunks in (("Reused", [pair for pair in target if pair in base]),
                              ("Missing", missing), ("UniqueMissing", set(missing))):
            require(plan[field + "Chunks"] == len(chunks) and
                    plan[field + "Bytes"] == sum(n for _, n in chunks), f"{stem} plan {field}")
    return files


def verify_csp(inputs, folder, rows, digests, decoded):
    files = {}
    for entry in rows["physical"]:
        suite, filename = entry["suite"], entry["file"]
        directory = folder / suite
        path = directory / filename
        data = path.read_bytes()
        stem, kind, _ = filename.split(".")
        target = (directory / (stem + "-target.indexed.csm")).read_bytes()
        args = (data,)
        if kind == "delta":
            args += ((directory / (stem + "-base.csm")).read_bytes(),
                     (inputs / (stem + "-base.bin")).read_bytes())
        key = suite + "/" + filename
        digest = sha(path)
        # Reuse an independent result only when the exact patch and all
        # producer inputs match. The matrix already checked the CSMs.
        cache_key = (digest, suite, stem, kind)
        if cache_key not in decoded:
            print("Checking both independent CSP implementations", key, flush=True)
            verdict = decode.decode(*args)
            require(verdict["verdict"] == "valid" and forward_apply.apply(*args) == verdict,
                    f"{key} decoder disagreement: {verdict}")
            decoded[cache_key] = verdict
        verdict = decoded[cache_key]
        require(verdict["outputSha256"] == digests[stem + "-target.bin"] and
                verdict["outputLength"] == (inputs / (stem + "-target.bin")).stat().st_size,
                f"{key} decoded target")
        require(data[48:48+len(target)] == target, f"{key} embedded CSM differs")
        require(entry["fileDigest"] == data[-40:-8].hex() and len(data) == entry["PhysicalLength"],
                f"{key} physical metadata")
        files[key] = dict(entry, sha256=digest, decoded=verdict)
    return files


def candidate_version(value):
    # NuGet and MSBuild receive the same normalized version on the command line.
    number = r"(?:0|[1-9][0-9]*)"
    pattern = rf"{number}\.{number}\.{number}(?:-[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*)?"
    if value == BASELINE or not re.fullmatch(pattern, value):
        raise argparse.ArgumentTypeError("choose a distinct normalized candidate version")
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path, help="fresh evidence directory")
    parser.add_argument("--feed", required=True, type=Path, help="flat nuget.org mirror")
    parser.add_argument("--candidate-feed", type=Path, help="isolated local feed with both packages")
    parser.add_argument("--candidate-version", type=candidate_version)
    parser.add_argument("--framework", choices=TFMS, help="narrow a diagnostic run to one TFM")
    parser.add_argument("--runtime-pair", action="store_true", help="include runtime 10.0.8 to 10.0.16")
    args = parser.parse_args()
    pairs = {"baseline": (args.feed, BASELINE)}
    if args.candidate_feed or args.candidate_version:
        if not (args.candidate_feed and args.candidate_version):
            parser.error("provide both a candidate feed and a distinct candidate version")
        pairs["candidate"] = (args.candidate_feed, args.candidate_version)
    tfms = (args.framework,) if args.framework else TFMS
    root = args.out.resolve()
    inputs = root / "inputs"
    root.mkdir(parents=True)
    dotnet(root / "sdk.log", "--info")
    write(root / "execution.json", {
        "command": sys.argv, "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "python": sys.version, "zstd": decode.zstd.zstd_version_info, "platform": platform.platform(),
        "commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO, text=True).strip(),
        "dirty": bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=REPO)),
        "frameworks": tfms,
        "source": {p.relative_to(REPO).as_posix(): sha(p)
                   for folder in (SOURCE, SOURCE.parent / "csm-fixtures", SOURCE.parent / "csp-fixtures")
                   for p in folder.iterdir() if p.suffix in {".cs", ".csproj", ".py", ".config"}},
    })
    prepare(inputs, args.feed, args.runtime_pair)
    digests = {p.relative_to(inputs).as_posix(): sha(p) for p in inputs.rglob("*") if p.is_file()}
    write(root / "inputs.json", digests)
    expected = {key: build(root / key, args.feed, *spec, tfms) for key, spec in pairs.items()}
    decoded = {}
    clients = {}
    shared = {}
    for tfm in tfms:
        clients[tfm] = {key: root / key / "app/bin/Release" / tfm / "Consumer.dll" for key in pairs}
        for key in pairs:
            folder = root / key / tfm
            rows = run(root, inputs, tfm, clients[tfm][key], expected[key][tfm], "produce", folder, key)
            csm = verify_csm(folder, rows, digests)
            write(root / key / f"{tfm}-csm.json", csm)
            core = {k: rows[k] for k in ("scan", "manifest", "boundary")}
            if tfm == tfms[0] and key == "baseline":
                control = csm
                reference = core
                reference_folder = folder
            require(csm == control and core == reference, f"{key}/{tfm} CSM or scan differs from baseline")
            for name in csm:
                require(filecmp.cmp(reference_folder / name, folder / name, shallow=False),
                        f"{key}/{tfm} CSM bytes differ for {name}")
            if tfm != "net8.0":
                patches = verify_csp(inputs, folder, rows, digests, decoded)
                write(root / key / f"{tfm}-csp.json", patches)
            logical = {k: v for k, v in rows.items() if k != "physical"}
            require(logical == shared.setdefault(tfm, logical), f"{key}/{tfm} producer mismatch")

        if "candidate" in pairs:
            # Exercise the unchanged client compiled against 0.1.1 in the upgraded host.
            upgraded = root / "old-client" / tfm
            shutil.copytree(clients[tfm]["candidate"].parent, upgraded)
            clients[tfm]["old-client"] = upgraded / "Consumer.dll"
            shutil.copyfile(clients[tfm]["baseline"], clients[tfm]["old-client"])
    write(root / "clients.json", {tfm: {k: sha(p) for k, p in group.items()} for tfm, group in clients.items()})

    results = {}
    verdicts = {}
    for source_tfm, client_tfm in itertools.product(tfms, repeat=2):
        # The Core-only client exercises the common CSM bytes. Patch clients
        # also read each other's output across the two compression backends.
        if (source_tfm == "net8.0") != (client_tfm == "net8.0"):
            continue
        for producer, client in itertools.product(pairs, clients[client_tfm]):
            label = f"{producer}-{source_tfm}-to-{client}"
            graph = expected["candidate" if client == "old-client" else client]
            rows = run(root, inputs, client_tfm, clients[client_tfm][client], graph[client_tfm],
                       "consume", root / producer / source_tfm, label)
            require({k: v for k, v in rows.items() if k != "apply"} == shared[source_tfm],
                    f"{label} common contract")
            require(rows == verdicts.setdefault(client_tfm, rows), f"{label} verdict mismatch")
            results[f"{label}-{client_tfm}"] = {k: len(v) for k, v in rows.items()}

    require(digests == {p.relative_to(inputs).as_posix(): sha(p) for p in inputs.rglob("*") if p.is_file()},
            "inputs changed during validation")
    write(root / "results.json", results)
    print(f"PASS {len(results)} producer/consumer/TFM combinations, {len(decoded)} distinct CSP files")


if __name__ == "__main__":
    main()
