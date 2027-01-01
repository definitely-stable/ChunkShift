"""Short Linux x64 study of the direct GlobalIndex candidate. See V1-SEGMENTS.md."""

import argparse
from datetime import datetime, timezone
from hashlib import file_digest, sha256
import json
from math import ceil, isfinite
from pathlib import Path
import shutil
import struct

from v1_scale import REPO, PROFILES, launch, metadata, require
from v1_segment_oracle import Limits, compare, read_catalog

EXPERIMENT = "REPO-INDEX-006"
PART = 500_000
REAL = {"blake": 1000, "mixed": 8000, "ceiling": 250_000}
PERIODS = [0, 1000, 100, 10]
INPUT = {
    "ceiling": "fff99b2cf8849871dee7df8392907e53ac8e489f41724ce5afd622d54de061e0",
    "mixed": "9e857c82327b86099303651141fc6e8b4a2e1bd4592eb22075f02ecaf8e3c384",
    "blake": "9b5906cf8b73dd6b6af70d754899b3d4322309bfef693989768d6fade00ec6bd",
}


def sources():
    files = ["Program.cs", "V1Scale.cs", "V1Segments.cs", "V1SegmentQueries.cs", "V1SegmentScale.cs",
             "v1_segments.py", "v1_segment_oracle.py", "v1_scale.py", "v1_pack_verifier.py", "v1_zstd_window.py",
             "../csm-fixtures/blake3_reference.py", "V1-SEGMENTS.md",
             "../../docs/architecture/GLOBAL-INDEX-V1-CANDIDATE.md"]
    for folder in ("Indexes", "Packs"):
        files += ["../../" + str(p.relative_to(REPO)) for p in (REPO / "src/ChunkShift.Repository" / folder).glob("*.cs")]
    return sorted(files)


def projection():
    # 2,000 ranges times their complete table, including repeated descriptors.
    return {name: 96 + 208 * 2000 + 62 * 10**9 + 76 * rows * 2000
            for name, rows in (("local", 125), ("allPacks", 250_000))}


def token(rank, kind=0):
    head = (rank << 34) | kind
    mask = 2**64 - 1
    return struct.pack(">QQQQ", head, head ^ mask, rank * 0x9E3779B97F4A7C15 & mask, head ^ 0x3C6EF372FE94F82A)


def check_images(directory, inv, period=0):
    pin = bytes.fromhex(inv["catalog"])
    limits = Limits(total_rows=100_000_000, total_bytes=8 << 30)
    parent, entries = read_catalog((directory / (pin.hex() + ".gic")).read_bytes(), pin, limits)
    require(parent is None and len(entries) == inv["segments"], "Synthetic catalog")
    copies = PART // period if period else 0
    allocated = 0
    for part, e in enumerate(entries):
        require((e.level, e.suite, e.keys, e.copies, e.packs) ==
                (1, 2, PART, copies, 125 + ceil(copies / 4000)), "Synthetic dimensions")
        require((e.first, e.last) == (token(PART * part), token(PART * (part + 1) - 1)), "Key bounds")
        image = directory / (e.digest.hex() + ".gix")
        stat = image.stat()
        allocated += stat.st_blocks * 512
        require(stat.st_size == e.size, "Wrong file length")
        with image.open("rb") as f:
            def at(offset, length):
                f.seek(offset)
                return f.read(length)
            require(at(e.size - 32, 32) == e.digest, "Wrong identity")
            require(at(64, 32) == e.first and at(64 + 32 * (PART - 1), 32) == e.last, "Key endpoints")
            table = e.size - 32 - 76 * e.packs
            for p in (0, 124):
                index = part * 125 + p
                expected = struct.pack("<32s32sQI", token(index, 2), token(index, 3), 244168, 4000)
                require(at(table + p * 76, 76) == expected, "Pack table bounds")
    return allocated


def pack_fingerprint(paths):
    digest = sha256()
    for path in paths:
        with path.open("rb") as f:
            digest.update(file_digest(f, "sha256").digest())
    return digest.hexdigest()


def is_hash(h):
    return isinstance(h, str) and len(h) == 64 and bytes.fromhex(h).hex() == h


def cost(sample):
    require(all(isfinite(sample[k]) and sample[k] >= 0 for k in ("ms", "cpuMs", "allocated"))
            and sample["ms"] > 0, "Invalid cost counters")


def memory(sample, prior):
    require(sample["peak"] >= sample["rss"] > 0 and sample["managed"] > 0 and
            all(sample[k] >= prior.get(k, 0) for k in ("peak", "major", "minor")), "Invalid process counters")


def inventory(inv, keys, copies, rows, slots):
    require(is_hash(inv["catalog"]) and (inv["keys"], inv["extras"], inv["packRows"], inv["segments"]) ==
            (keys, copies, rows, slots), "Catalog dimensions")
    require(inv["bytes"] == 96 * slots + 62 * keys + 34 * copies + 76 * rows and
            inv["catalogBytes"] == 96 + 112 * slots and inv["total"] == inv["bytes"] + inv["catalogBytes"],
            "Space accounting")


def admission(item, count, packs):
    inv = item["inventory"]
    report = item["admission"]["report"]
    cost(item["admission"]["cost"])
    require((report["locations"], report["packs"], report["segmentsOpened"], report["bytesOpened"]) ==
            (count, packs, inv["segments"], inv["bytes"]), "Admission coverage")
    require(0 <= report["peakTemporaryBytes"] <= report["spillBytesWritten"] <= count * 92 and
            0 <= report["runs"] <= 16 and (report["runs"] == 0) == (report["spillBytesWritten"] == 0),
            "Admission spill")


def batch(sample, count, hits, segments, size):
    require((sample["queries"], sample["hits"], sample["segmentsOpened"], sample["bytesOpened"],
             sample["maximumResidentBytes"]) == (count, hits, segments, size * segments, size),
            "Batch answers, I/O or image budget")
    cost(sample["cost"])


def audit_scale(result, start):
    observed = result["samples"]
    levels = [2, 20, 200] if result["projectedMs"] <= 90_000 else [2, 20]
    require(len(observed) == len(levels) and result["elapsedMs"] > 0, "Scale time policy")
    previous, prior = 0, start
    for item, slots in zip(observed, levels, strict=True):
        inv = item["inventory"]
        inventory(inv, PART * slots, 0, 125 * slots, slots)
        require(item["newKeys"] == PART * (slots - previous), "Incremental work")
        previous = slots
        cost(item["build"])
        cost(item["open"])
        memory(item["before"], prior)
        memory(item["after"], item["before"])
        prior = item["after"]
        require(item["allocatedOnDisk"] >= inv["bytes"], "Sparse synthetic files")
        size = inv["bytes"] // slots
        point = item["points"]
        cost(point["emptyView"])
        require((point["segmentsOpened"], point["maximumResidentBytes"], point["bytesOpened"]) == (1, size, size),
                "Point cache")
        require(point["frequency"] > 0 and len(point["ticks"]) == 256 and min(point["ticks"]) > 0,
                "Invalid point samples")
        for sample, count in zip(item["local"], (1000, 10_000, 1_000_000), strict=True):
            batch(sample, count, count * 3 // 4, 2, size)
        batch(item["spread"], 1000, 1000 - slots, slots, size)


def audit_copies(results, baseline):
    for item, period in zip(results, PERIODS, strict=True):
        inv = item["inventory"]
        copies = PART // period if period else 0
        rows = 250 + 2 * ceil(copies / 4000)
        require(item["period"] == period and item["allocatedOnDisk"] >= inv["bytes"], "Copy workload")
        inventory(inv, 10**6, copies * 2, rows, 2)
        if not period:
            require(inv == baseline, "Zero-copy image reproduction")
        cost(item["cost"])
        admission(item, 10**6 + copies * 2, rows)
        require(item["admission"]["report"]["runs"] == 0, "Ordered packs must avoid sort")
        batch(item["batch"], 10**6, 10**6 + copies * 2, 2, inv["bytes"] // 2)


def audit_real(profile, sample):
    item = sample["result"]
    p, count, copies = PROFILES[profile]
    inv = item["inventory"]
    slots, width = inv["segments"], REAL[profile]
    require(ceil(count / width) <= slots <= ceil(count / (width - 1)), "Whole-key partitions")
    require(p <= inv["packRows"] <= p * slots and item["name"] == profile, "Pack table coverage")
    inventory(inv, count - copies, copies, inv["packRows"], slots)
    cost(item["rebuild"])
    admission(item, count, p)
    expected_spill, runs = (92 * count, 16) if profile == "ceiling" else (0, 0)
    require((item["runs"], item["peakRunReaders"], item["spillBytesWritten"], item["peakTemporaryBytes"]) ==
            (runs, runs, expected_spill, expected_spill), "Rebuild sort budget")
    require(item["packs"] == p and item["physicalBytes"] == sample["inputBytes"] and
            item["decodedBytes"] == 8 * (count - 2 * copies) + 2048 * copies and
            sample["inputSha256"] == INPUT[profile], "Pack input")
    require(sample["oracle"] == dict(catalogSha256=inv["catalog"], segments=slots,
                                    packs=p, locations=count, rows=count), "Real-pack oracle mismatch")
    merge = item["merge"]
    if profile != "mixed":
        require(merge is None, "Unexpected compaction")
        return
    cost(merge["cost"])
    require(merge["inputs"] == 8 and merge["outputs"] == slots and merge["bytesWritten"] == inv["bytes"]
            and merge["bytesRead"] == 8 * 96 + 62 * count + 8 * 64 * 76, "Compaction bytes")
    require(is_hash(merge["parent"]) and is_hash(merge["catalog"]) and
            len({inv["catalog"], merge["parent"], merge["catalog"]}) == 3, "Compaction identity")
    require(sample["mergeOracle"] == dict(sample["oracle"], catalogSha256=merge["catalog"]),
            "Compaction differs from the original packs")


def budgets(workers):
    items = workers["scale"]["result"]["samples"]
    storage = [item["inventory"] for item in items + workers["copies"]["result"]]
    return dict(physical100M=items[-1]["inventory"]["keys"] == 100_000_000,
                primary=all((v["bytes"] - 96 * v["segments"] - 34 * v["extras"] - 76 * v["packRows"])
                            <= 64 * v["keys"] for v in storage),
                local=all(v["total"] <= 72 * v["keys"] for v in storage),
                rss=all(w["finish"]["peak"] <= 1 << 30 for w in workers.values()))


def audit(data):
    require(data["experiment"] == EXPERIMENT and data["issues"] == [145] and data["dirty"] is False, "Run provenance")
    commit = data["commit"]
    require(len(bytes.fromhex(commit)) == 20 and len(commit) == 40 and
            data["runId"] == f'{EXPERIMENT}/RUN-{datetime.fromisoformat(data["startedUtc"]):%Y%m%d}-'
                             f'{data["sequence"]}-{commit[:7]}-linux-x64', "Wrong RunId")
    require(datetime.fromisoformat(data["finishedUtc"]) > datetime.fromisoformat(data["startedUtc"]), "Run clock")
    definition = data["sourceSha256"]
    require(sha256(json.dumps(definition, sort_keys=True).encode()).hexdigest() == data["definitionSha256"]
            and all(is_hash(v) for v in definition.values()) and set(sources()) == set(definition), "Definition")
    require(is_hash(data["binariesSha256"]["ChunkShift.Repository.dll"]) and
            is_hash(data["binariesSha256"]["ChunkShift.Repository.PackLab.dll"]), "Binary pins")
    workers = data["workers"]
    require(set(workers) == {"scale", "copies", "fanout", *REAL}, "Worker set")
    for w in workers.values():
        memory(w["start"], {})
        memory(w["finish"], w["start"])
        require(w["runtime"] == workers["scale"]["runtime"], "Mixed runtimes")
    scale = workers["scale"]["result"]
    audit_scale(scale, workers["scale"]["start"])
    audit_copies(workers["copies"]["result"], scale["samples"][0]["inventory"])
    fan = workers["fanout"]["result"]
    cost(fan["build"])
    cost(fan["open"])
    require((fan["keys"], fan["packs"], fan["bytes"], fan["verified"]) == (PART, 250_000, 50_000_096, PART)
            and is_hash(fan["segment"]), "High fan-out fragment")
    for profile in REAL:
        audit_real(profile, workers[profile])
    require(data["projection"] == projection() and data["budgets"] == budgets(workers), "Decision or projection")


def run(root, packs, sequence):
    root.mkdir(exist_ok=False, parents=True)
    data = metadata(EXPERIMENT, sequence, [145], sources())
    require(not data["dirty"] and not root.is_relative_to(REPO), "Start clean and write outside the checkout")
    require(shutil.disk_usage(root).free >= 9 << 30, "Need 9 GiB scratch space")
    workers = {}
    data.update(sequence=sequence, workers=workers, projection=projection())
    generate = packs is None
    packs = packs or root / "packs"
    for profile in REAL:
        folder = packs / profile
        if generate:
            launch("v1-scale", "prepare", profile, folder)
        paths = [folder / f"{i}.pack" for i in range(PROFILES[profile][0])]
        pin = pack_fingerprint(paths)
        require(pin == INPUT[profile], "Unexpected corpus " + profile)
        sample = launch("index-recover", profile, folder, root / profile)
        sample.update(inputSha256=pin, inputBytes=sum(p.stat().st_size for p in paths))
        workers[profile] = sample
        print(profile, "verified rebuild complete", flush=True)

    for name in ("copies", "fanout", "scale"):
        workers[name] = launch("index-" + name, root / name)
        print(name, "complete", flush=True)
    # Keep raw samples even if a subsequent independent check or guard fails.
    (root / "workers.json").write_text(json.dumps(data, indent=2) + "\n")

    fan = workers["fanout"]["result"]
    with (root / "fanout" / (fan["segment"] + ".gix")).open("rb") as f:
        # Independent extent, both ends of each half and pack-table checks.
        require(f.seek(0, 2) == 50_000_096, "Fan-out image size")
        for i in (0, 249_999, 250_000, 499_999):
            f.seek(64 + i * 32)
            require(f.read(32) == token(999_500_000 + i), "Fan-out key")
            p, frame = i % 250_000, 3998 + i // 250_000
            f.seek(64 + 32 * PART + 4 * i)
            require(struct.unpack("<I", f.read(4))[0] == p, "Fan-out pack ordinal")
            f.seek(64 + 36 * PART + 4 * i)
            require(struct.unpack("<I", f.read(4))[0] == frame, "Fan-out frame ordinal")
            f.seek(64 + 62 * PART + 76 * p)
            require(f.read(76) == struct.pack("<32s32sQI", token(p, 2), token(p, 3), 244168, 4000), "Fan-out pack")
    for item in workers["scale"]["result"]["samples"]:
        item["allocatedOnDisk"] = check_images(root / "scale", item["inventory"])
    for item in workers["copies"]["result"]:
        period = item["period"]
        item["allocatedOnDisk"] = check_images(root / "copies" / f"copy-{period}", item["inventory"], period)
    for profile in REAL:
        sample = workers[profile]
        item = sample["result"]
        paths = [packs / profile / f"{i}.pack" for i in range(PROFILES[profile][0])]
        sample["oracle"] = compare(root / profile / (item["inventory"]["catalog"] + ".gic"), paths)
        if item["merge"]:
            sample["mergeOracle"] = compare(root / profile / "merge" / (item["merge"]["catalog"] + ".gic"), paths)
        require(pack_fingerprint(paths) == INPUT[profile], "A source pack changed")
        print(profile, "independent decode complete", flush=True)
    data.update(budgets=budgets(workers), finishedUtc=datetime.now(timezone.utc).isoformat())
    (root / "results.json").write_text(json.dumps(data, indent=2) + "\n")
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--audit", action="store_true")
    parser.add_argument("--packs", type=Path, help="reuse explicitly named scale fixtures")
    parser.add_argument("--sequence", default="001")
    args = parser.parse_args()
    require(len(args.sequence) == 3 and args.sequence.isascii() and args.sequence.isdigit(), "Three-digit sequence")
    record = (json.loads((args.directory / "results.json").read_text()) if args.audit else
              run(args.directory.resolve(), args.packs.resolve() if args.packs else None, args.sequence))
    audit(record)
    print(record["runId"], "audit passed", record["budgets"])
