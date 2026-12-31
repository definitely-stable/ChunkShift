"""REPO-INDEX-002. Pair immutable A and E2 staging, recovery and two compaction windows."""

import argparse
from contextlib import closing
from datetime import datetime, timezone
from hashlib import file_digest, sha256
from http.client import HTTPConnection
import json
import os
from pathlib import Path
from statistics import median
import struct
from tempfile import TemporaryDirectory
from time import monotonic_ns

from v1_first import ASSEMBLY, EXPERIMENT, peak, resources, worker
from v1_http_origin import Origin
from v1_lifecycle_oracle import check
from v1_scale import BIN, DLL, PROFILES, REPO, launch, metadata, require
from v1_section_oracle import HEADER, verify
from v1_segment_oracle import read_catalog
from v1_segments import INPUT, cost, is_hash, pack_fingerprint, sources

STAGES = ("build", "recover", "compact", "localized")
INPUTS = ("stable", "changes", "single")
MODES = ("direct", "e2")
COPY = {"mixed": "9c0f72ced6c26b0e2e4850f1e1a2fde056e45c1327478dcebecb00735e6ab422",
        "blake": "ba7552efaebaf1343a1db7db6e615160b62089d977308fa0b6f5e7c9e166fd12"}
TARGETS = {"mixed": 512 << 10, "blake": 32 << 10}


def files():
    return sources() + ["V1-LIFECYCLE.md", "V1Lifecycle.cs", "v1_lifecycle.py", "v1_lifecycle_oracle.py",
                        "v1_first.py", "v1_section_oracle.py", "v1_http_origin.py"] + [
        "../../src/ChunkShift.Repository/Indexes/Experimental/" + name
        for name in ("SectionFile.cs", "SectionLifecycle.cs", "SectionRanges.cs")]


def schedule():
    for r in range(4):
        for mode in MODES[::(-1 if r % 2 else 1)]:
            yield r, "mixed", mode
    for mode in reversed(MODES):
        yield 0, "blake", mode


def inventory(gic, sectioned):
    pin = gic[-32:]
    parent, entries = read_catalog(gic, pin)
    size = sum(e.size for e in entries)
    head = HEADER.pack(b"CSGE2D01", 1, 64, 0, len(gic), 64 + len(gic) + size, pin)
    return dict(catalog=pin.hex(), pin=sha256(head).hexdigest() if sectioned else "split",
                parent=parent.hex() if parent else None, sections=len(entries), extras=sum(e.copies for e in entries),
                locations=sum(e.keys + e.copies for e in entries), gixBytes=size,
                directoryBytes=len(gic) + 64 * sectioned)


def overlay(stable, delta):
    # Independent catalog encoding. Both fixtures have disjoint sets of segment identities.
    slots = bytearray(delta[64:-32])
    for offset in range(0, len(slots), 112):
        struct.pack_into("<H", slots, offset, 0)
    slots.extend(stable[64:-32])
    return sha256(struct.pack("<8sHHH2xI12x32s", b"CSIGEN01", 1, 64, 1, len(slots) // 112,
                              stable[-32:]) + slots).hexdigest()


def objects(gic, sectioned):
    info = inventory(gic, sectioned)
    if sectioned:
        return {info["pin"] + ".e2": info["directoryBytes"] + info["gixBytes"]}
    _, slots = read_catalog(gic, gic[-32:])
    return {**{e.digest.hex() + ".gix": e.size for e in slots}, info["catalog"] + ".gic": len(gic)}


def download(source, sizes, target, *, delay_ms=0, pace=None):
    """Fetch a complete snapshot for independent recovery checks. Optionally time a paced GET pass."""
    with Origin({k: source / k for k in sizes}, delay_ms=delay_ms, pace=pace) as origin, \
            closing(HTTPConnection(*origin.server_address, timeout=5)) as http:
        start = monotonic_ns()
        for name, size in sizes.items():
            tag = '"' + name[:64] + '"'
            headers = {"If-Match": tag}
            if pace is not None:
                headers["X-CS-Phase"] = "0"
            sectioned = name.endswith(".e2")
            if sectioned:
                headers["Range"] = f"bytes=0-{size-1}"
            http.request("GET", "/" + name, headers=headers)
            with http.getresponse() as response, (target / name).open("xb") as file:
                require(response.status == (206 if sectioned else 200) and response.getheader("ETag") == tag and
                        response.getheader("Content-Length") == str(size) and
                        response.getheader("Content-Range") == (f"bytes 0-{size-1}/{size}" if sectioned else None),
                        "HTTP snapshot response")
                while block := response.read(64 << 10):
                    file.write(block)
                require(file.tell() == size, "Incomplete download")
        elapsed = monotonic_ns() - start
        for name in sizes:
            with (target / name).open("rb") as dest, (source / name).open("rb") as src:
                require(file_digest(dest, "sha256").digest() == file_digest(src, "sha256").digest(), "Object changed")
        require(origin.wait_idle() and {e["name"]: e["sent"] for e in origin.events} == sizes and
                len(origin.events) == len(sizes), "Remote object ledger")
        receipt = {"gets": len(origin.events), "bytes": sum(e["sent"] for e in origin.events)}
        if pace is not None:
            require(origin.connections == 1 and [e["name"] for e in origin.events] == list(sizes), "GET order")
            receipt.update(ns=elapsed, charges=pace.charges[0])
        return receipt


def directory(folder, info):
    if info["pin"] == "split":
        path, offset = folder / (info["catalog"] + ".gic"), 0
    else:
        path, offset = folder / (info["pin"] + ".e2"), 64
    with path.open("rb") as f:
        f.seek(offset)
        return f.read(info["directoryBytes"] - offset)


def verify_outputs(root, records, paths, copy):
    """Recheck every byte against the pins and bind each distinct GIX set to physical packs."""
    canonical, remote = {}, {}
    for w in records:
        mode = w["mode"]
        sectioned = mode == "e2"
        base = root / f'{w["profile"]}-{w["round"]}-{mode}'
        for key in (*INPUTS, *STAGES):
            folder = base / (key if key in ("build", "recover") else "merge")
            info = w[key] if key in INPUTS else w[key]["image"]
            gic = directory(folder, info)
            require(inventory(gic, sectioned) == info and canonical.setdefault(key, gic) == gic,
                    "Catalog changed across repetitions or layouts")
            _, entries = read_catalog(gic, gic[-32:])
            if sectioned:
                # The header and every child digest must match the corresponding split object.
                verify(folder / (info["pin"] + ".e2"), info["catalog"], full=False)
            else:
                for e in entries:
                    data = (folder / (e.digest.hex() + ".gix")).read_bytes()
                    require(len(data) == e.size and sha256(data[:-32]).digest() == data[-32:] == e.digest, "GIX changed")
            if key not in STAGES or w["round"]:
                continue
            with TemporaryDirectory() as tmp:
                target = Path(tmp)
                receipt = download(folder, objects(gic, sectioned), target)
                # Recovered GIC and full compaction must use the exact same children
                # as the fresh build. Check the two distinct sets field by field.
                if key in ("build", "localized"):
                    selected = paths if key == "build" else paths[::2] + [copy]
                    receipt["oracle"] = check(target, info["catalog"], info["pin"], selected, info["parent"])
                remote.setdefault(mode, {})[key] = receipt
    return dict(gic={k: v.hex() for k, v in canonical.items()}, remote=remote)


def audit_profile(data, profile):
    n, count, copies = PROFILES[profile]
    evidence = data["checks"][profile]
    gic = {k: bytes.fromhex(v) for k, v in evidence["gic"].items()}
    require(set(gic) == set(INPUTS + STAGES) and gic["build"] == gic["recover"], "Rebuild differs")
    rows = {k: read_catalog(v, v[-32:])[1] for k, v in gic.items()}
    require(rows["build"] == rows["compact"] and all(e.level == 1 and e.suite == (2 if profile == "mixed" else 1)
            and e.size <= TARGETS[profile] for entries in rows.values() for e in entries), "Wrong stable image")
    for mode in MODES:
        e2 = mode == "e2"
        images = {k: inventory(v, e2) for k, v in gic.items()}
        for k, expected in zip(INPUTS, (count // 2, count // 2, 1), strict=True):
            info = images[k]
            require(info["locations"] == expected and not info["extras"] and not info["parent"], "Invalid input")
        for stage in STAGES:
            info = images[stage]
            local = stage == "localized"
            addition = "single" if local else "changes"
            parent = overlay(gic["stable"], gic[addition]) if stage in ("compact", "localized") else None
            expected = (n // 2 + 1, count // 2 + 1, 1) if local else (n, count, copies)
            require((info["parent"], info["locations"], info["extras"]) == (parent, *expected[1:]), "Wrong output")
            receipt = evidence["remote"][mode][stage]
            require((receipt["gets"], receipt["bytes"]) ==
                    (1 if e2 else len(rows[stage]) + 1, info["directoryBytes"] + info["gixBytes"]), "GETs")
            if stage in ("build", "localized"):
                proof = receipt["oracle"]
                require(is_hash(proof["sha256"]) and proof["sha256"] ==
                        evidence["remote"]["direct"][stage]["oracle"]["sha256"] and
                        proof == dict(catalog=info["catalog"], pin=info["pin"], parent=parent, packs=expected[0],
                                      sections=info["sections"], locations=expected[1], extras=expected[2],
                                      bytes=receipt["bytes"], sha256=proof["sha256"],
                                      segments=[[e.digest.hex(), e.size] for e in rows[stage]]), "Oracle differs")
            for w in data["workers"]:
                if (w["mode"], w["profile"]) != (mode, profile):
                    continue
                require(all(w[k] == images[k] for k in INPUTS), "Wrong input views")
                s = w[stage]
                cost(s["cost"])
                cost(s["admission"]["cost"])
                report = s["admission"]["coverage"]
                require(s["image"] == info and (report["packs"], report["locations"], report["segmentsOpened"],
                        report["bytesOpened"]) == (*expected[:2], info["sections"], info["gixBytes"]) and
                        0 <= report["peakTemporaryBytes"] <= w["maxTemporaryBytes"], "Admission coverage")
                if parent is None:
                    require(s["packs"] == n and s["physicalBytes"] == evidence["physicalBytes"] and
                            s["decodedBytes"] == (count - 2*copies)*8 + 2*copies*1024 and
                            0 <= s["peakRunReaders"] <= 4 and 0 <= s["runs"]*92 <= s["spillBytesWritten"] and
                            (info["gixBytes"] if e2 else 0) <= s["peakTemporaryBytes"] <= w["maxTemporaryBytes"],
                            "Spill accounting")
                    continue
                prior = set(rows["stable"] + rows[addition])
                kept = prior.intersection(rows[stage])
                require(len(kept) == (len(rows["stable"]) - 1 if local else 0) and
                        (s["inputs"], s["outputs"], s["bytesRead"], s["bytesWritten"], s["reused"]) ==
                        (len(prior - kept), len(set(rows[stage]) - kept), sum(e.size for e in prior - kept),
                         sum(e.size for e in set(rows[stage]) - kept), sum(e.size for e in kept)), "Merge accounting")


def audit(data):
    start = datetime.fromisoformat(data["startedUtc"])
    commit, source = data["commit"], data["sourceSha256"]
    require(data["dirty"] is False and data["experiment"] == EXPERIMENT and data["issues"] == [145]
            and len(bytes.fromhex(commit)) == 20 and len(data["sequence"]) == 3 and data["sequence"].isdigit()
            and data["runId"] == f'{EXPERIMENT}/RUN-{start:%Y%m%d}-{data["sequence"]}-{commit[:7]}-linux-x64'
            and datetime.fromisoformat(data["finishedUtc"]) > start and set(source) == set(files())
            and all(is_hash(h) for h in source.values()) and is_hash(data["binariesSha256"][ASSEMBLY])
            and is_hash(data["binariesSha256"][DLL.name]) and data["cpuNumber"] >= 0
            and sha256(json.dumps(source, sort_keys=True).encode()).hexdigest() == data["definitionSha256"],
            "Provenance")
    for key, w in zip(schedule(), data["workers"], strict=True):
        require((w["round"], w["profile"], w["mode"]) == key and w["stableTargetBytes"] == TARGETS[key[1]]
                and w["maxTemporaryBytes"] == 32 << 20, "Worker order or policy")
        resources(w)
    for profile in TARGETS:
        check_data = data["checks"][profile]
        require(check_data["packPin"] == INPUT[profile] and check_data["copyPin"] == COPY[profile], "Corpus")
        audit_profile(data, profile)


def run(root, packs, cpu, seq):
    require(not root.is_relative_to(REPO) and cpu in os.sched_getaffinity(0), "External output and permitted CPU")
    os.sched_setaffinity(0, {cpu})
    root.mkdir(exist_ok=False, parents=True)
    data = metadata(EXPERIMENT, seq, [145], files())
    require(not data["dirty"] and all(data["commit"].encode() in path.read_bytes()
                                     for path in (DLL, BIN / ASSEMBLY)), "Use a clean Release build")
    data.update(sequence=seq, cpuNumber=cpu, workers=[], checks={})
    inputs = {}
    for p in TARGETS:
        paths = [packs / p / f"{i}.pack" for i in range(PROFILES[p][0])]
        require(pack_fingerprint(paths) == INPUT[p], "Unexpected source packs")
        copy = root / ("copy-" + p) / "0.pack"
        launch("v1-scale", "prepare", "copy-" + p, copy.parent)
        inputs[p] = paths, copy, pack_fingerprint([copy])
    for r, p, mode in schedule():
        sample = worker(DLL, "index-lifecycle", mode, p, packs / p, inputs[p][1].parent, root / f"{p}-{r}-{mode}")
        data["workers"].append(dict(sample, round=r))
        print("checked", r, p, mode, flush=True)
    for p, (paths, copy, pin) in inputs.items():
        outputs = verify_outputs(root, [w for w in data["workers"] if w["profile"] == p], paths, copy)
        require(pack_fingerprint(paths) == INPUT[p] and pack_fingerprint([copy]) == pin, "Packs changed")
        outputs.update(packPin=INPUT[p], copyPin=pin, physicalBytes=sum(path.stat().st_size for path in paths))
        data["checks"][p] = outputs
    data["finishedUtc"] = datetime.now(timezone.utc).isoformat()
    (root / "results.json").write_text(json.dumps(data, separators=(",", ":")) + "\n")
    return data


def report(data):
    print(data["runId"])
    for mode in MODES:
        samples = [w for w in data["workers"] if w["profile"] == "mixed" and w["mode"] == mode]
        print(mode, "peak RSS", max(map(peak, samples)))
        for key in STAGES:
            times = [w[key]["cost"]["ms"] for w in samples]
            s = samples[0][key]
            size = s["image"]["directoryBytes"] + s["image"]["gixBytes"]
            changed = size - (s.get("reused", 0) if mode == "direct" else 0)
            print(key, "ms (min, median, max)", [round(x, 2) for x in (min(times), median(times), max(times))],
                  "snapshot", size, "new immutable bytes", changed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--audit", action="store_true")
    parser.add_argument("--packs", type=Path)
    parser.add_argument("--cpu", type=int)
    parser.add_argument("--sequence", default="009")
    args = parser.parse_args()
    if args.audit:
        data = json.loads((args.root / "results.json").read_bytes())
    else:
        require(args.packs and len(args.sequence) == 3 and args.sequence.isdigit(), "Specify --packs and sequence")
        data = run(args.root.resolve(), args.packs.resolve(), args.cpu, args.sequence)
    audit(data)
    report(data)
