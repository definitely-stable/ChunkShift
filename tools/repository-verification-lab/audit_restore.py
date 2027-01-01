"""Replay the retained REPO-VERIFY-002 restore traces and check every measured row.

RestoreTrial checks output bytes and runs the unrecorded warmup. This audit
checks the logical requests and phase counters retained in the TSVs.
"""

import argparse
from collections import namedtuple
import gzip
import hashlib
import math
from pathlib import Path
import re

SUITES = ("sha256", "blake3")
ORDERS = ("BFZDPW", "FDBWZP", "DWFPBZ", "WPDZFB", "PZWBDF", "ZBPFWD")
TRACE = "suite readers worker phase window ordinal raw stored zstd key"
RESULT = ("name suite readers sample position lane phase files requests logical stored "
          "reader_ms total_ms cpu_ms allocated rss hits avoided retained admitted reads stored_hash corpus pack")
Frame = namedtuple("Frame", "raw stored zstd key")

# Corpus SHA-256 and SHA-256 of first-pass "ordinal\traw\tkey\n" rows for
# one reader, SHA-256 then BLAKE3. Compression sizes may vary by encoder.
FIXTURES = {
    "raw": ("f1c3c9dbace9de18b3ed8bce268ae2c29c4f40638df4a6d139ffa3c725ac15a2",
            "85134f93869fccc0ce4c5520ebff96fb04ed667c9ced9fd67f109c81f0642c14"),
    "zstd": ("6a49e6c3371190d4c455b1dba23f8d2288fbcd4c801f87062bd2de46aaa2bd49",
             "e85b1b3d5f96ca349dcf0f6681b5ccd3198c58ea766900fe4202b127a66ff5e3"),
    "source": ("5fdc5a67e2a0e88fee6773f8aaa4557f353ad21ebba776e52b49a48c54cf4ba0",
               "b3ae71537cf482f7197772bd2cbb848db156dd915a817cd8bb39064e999d2382"),
    "managed": ("f58f88f18d32d6d608ef69831a882d4bb5cbe54432449d7763391dcca327c8f2",
                "882e2fd08497744e66be5507a0a05727a3358c4d47df3a7febd0441640226ade"),
}
# Per-file cut counts from tools/reference/fastcdc_reference.py, first preset.
FILE_CHUNKS = {
    "managed": [1, 2, 2, 4, 1, 2, 2, 2, 1, 2, 8, 1, 3, 8, 1, 2, 2, 4, 1, 1, 2, 2, 1, 1, 9, 1, 4, 8],
    "source": [1 + (i in {2, 20, 23, 24, 27, 39, 53, 58, 62, 63, 66, 84, 85, 87, 101, 110, 114, 115, 118, 136})
               for i in range(142)],
}


def require(condition, detail):
    if not condition:
        raise ValueError(f"Restore evidence mismatch: {detail}")


def table(path, schema):
    compressed = path.with_suffix(".tsv.gz")
    require(path.is_file() != compressed.is_file(), f"expected one plain or gzip file for {path}")
    with (path.open("rb") if path.is_file() else gzip.open(compressed, "rb")) as stream:
        data = stream.read(1 << 20)
        require(getattr(stream, "mtime", 0) == 0, f"{compressed} mtime")
    require(len(data) < 1 << 20 and data.endswith(b"\n"), f"{path} size or final newline")
    header, *lines = data[:-1].decode("ascii").split("\n")
    columns = schema.split()
    require(header == "\t".join(columns), f"{path} header")
    return [dict(zip(columns, line.split("\t"), strict=True)) for line in lines]


def schedule(source, phase, worker, first):
    if phase == "first":
        return 0, list(range(64))
    if phase in ("hot", "mixed"):
        state = 139 + worker + (100 if phase == "mixed" else 0)
        order = []
        for _ in range(384 if phase == "hot" else 128):
            state = (state * 1664525 + 1013904223) % 2**32
            order.append(48 + (state >> 28) if phase == "hot" else state >> 26)
        return 0, order
    files, cursor = [], 0
    for i, size in enumerate(FILE_CHUNKS[source]):
        if phase == "ordered" or i % 3 != 1:
            files.append(first[cursor:cursor + size])
        cursor += size
    require(cursor == len(first), "file boundaries")
    if phase == "selected":
        files = [file for i, file in enumerate(files) for _ in range(2 if i % 4 == 0 else 1)]
    return len(files), [ordinal for file in files for ordinal in file]


def plans(path, name, source):
    rows = table(path, TRACE)
    trace = iter(rows)
    phases = ("ordered", "selected") if source in FILE_CHUNKS else ("first", "hot", "mixed")
    digest = hashlib.sha256()
    p0 = name in ("raw", "managed-p0")
    geometry = None
    for suite in SUITES:
        frames, first = {}, []
        for r in rows:
            if (r["suite"], r["readers"], r["phase"]) != (suite, "1", phases[0]):
                continue
            ordinal = int(r["ordinal"])
            frame = Frame(int(r["raw"]), int(r["stored"]), int(r["zstd"]), r["key"])
            require(0 <= ordinal <= len(frames) and 0 < frame.stored <= frame.raw <= (256 << 10)
                    and frame.zstd == int(frame.stored < frame.raw),
                    (name, suite, ordinal, "encoding"))
            frames[ordinal] = frame
            first.append(ordinal)
            digest.update(f"{ordinal}\t{frame.raw}\t{frame.key}\n".encode())
        shape = [frame[:3] for frame in frames.values()]
        require(geometry is None or geometry == shape, (name, suite, "inconsistent frame sizes"))
        geometry = shape
        compressed = sum(frame.zstd for frame in frames.values())
        require(compressed == (0 if p0 else 62 if name == "managed" else len(frames)), (name, suite, "zstd"))
        physical = 168 + len(frames) * (68 if p0 else 60) + sum(f.stored for f in frames.values())
        for readers in ([1] if source in FILE_CHUNKS else [1, 4]):
            plan = {"open": (0, [])}
            for phase in phases:
                workers = []
                for worker in range(readers):
                    files, order = schedule(source, phase, worker, first)
                    windows, size = [], 0
                    for ordinal in order:
                        require(ordinal in frames, (name, suite, ordinal, "missing frame"))
                        frame = frames[ordinal]
                        if not windows or len(windows[-1]) == 256 or size + frame.raw > (8 << 20):
                            windows.append([])
                            size = 0
                        windows[-1].append(ordinal)
                        size += frame.raw
                        expected = (suite, readers, worker, phase, len(windows) - 1, ordinal, *frame)
                        row = next(trace, {})
                        require(tuple(row.values()) == tuple(map(str, expected)), (path, expected, row))
                    workers.append(windows)
                plan[phase] = files, workers
            yield suite, readers, frames, physical, plan
    require(next(trace, None) is None and digest.hexdigest() == FIXTURES[source][1], (path, "logical trace"))


def replay(lane, readers, frames, physical, plan):
    # Dict insertion order gives FIFO without promoting hits. Each reader
    # keeps its own queue across windows and phases of this sample only.
    caches = [{} for _ in range(readers)]
    reuse = [{} for _ in range(readers)]
    previous = [None] * readers
    result = {}
    for phase, (files, workers) in plan.items():
        requests = logical = stored = hits = avoided = admitted = reads = stored_hash = 0
        for worker, windows in enumerate(workers):
            cache = caches[worker]
            for window in windows:
                order = sorted(window) if lane in "DW" else window
                run = 0
                for i, ordinal in enumerate(order):
                    raw, length, compressed, _ = frames[ordinal]
                    requests += 1
                    logical += raw
                    stored += length
                    if lane in "DW":
                        if i == 0 or order[i - 1] + 1 != ordinal or run + length > (256 << 10):
                            reads += 1
                            run = 0
                        run += length
                    elif lane in "PZ":
                        reads += 1
                    if lane in "DWPZ" and compressed and ordinal not in cache:
                        stored_hash += length
                    if ordinal in cache:
                        hits += 1
                        avoided += raw
                        if lane == "P":
                            reuse[worker][ordinal] = min(8, reuse[worker][ordinal] + 1)
                    elif lane in "FP" or (lane == "W" and i + 1 < len(order) and order[i + 1] == ordinal):
                        charge = length + (raw if compressed else 0)
                        if lane == "P" and (len(cache) >= 16 or sum(cache.values()) + charge > (2 << 20)):
                            victim = next(iter(cache))
                            if reuse[worker][victim] > 1 and previous[worker] != ordinal:
                                reuse[worker][victim] -= 1
                                previous[worker] = ordinal
                                continue
                        previous[worker] = None
                        while len(cache) >= 16 or sum(cache.values()) + charge > (2 << 20):
                            victim = next(iter(cache))
                            cache.pop(victim)
                            reuse[worker].pop(victim)
                        cache[ordinal] = charge
                        reuse[worker][ordinal] = 0
                        if lane in "WP":
                            admitted += charge
        result[phase] = dict(files=files, requests=requests, logical=logical,
                             stored=physical * readers if phase == "open" else stored,
                             hits=hits, avoided=avoided, retained=sum(sum(c.values()) for c in caches),
                             admitted=admitted, reads=reads, stored_hash=stored_hash)
    return result


def predictions(path, name, source):
    for suite, readers, frames, physical, plan in plans(path, name, source):
        counts = {lane: replay(lane, readers, frames, physical, plan) for lane in "BDFWPZ"}
        for sample, order in enumerate(ORDERS, 1):
            for position, lane in enumerate(order, 1):
                for phase, expected in counts[lane].items():
                    yield (name, suite, readers, sample, position, lane, phase), expected


def audit(directory: Path, datasets=(*FIXTURES, "managed-p0")):
    for tfm in ("net10.0", "net11.0"):
        for name in datasets:
            source = name.removesuffix("-p0")
            path = directory / tfm / f"{name}.tsv"
            rows = table(path, RESULT)
            predicted = predictions(path.with_suffix(".trace.tsv"), name, source)
            packs = {}
            for row, (key, expected) in zip(rows, predicted, strict=True):
                require(tuple(row.values())[:7] == tuple(map(str, key)), (tfm, key))
                for field, value in expected.items():
                    if row["lane"] in ("B", "F") and field in ("admitted", "reads", "stored_hash"):
                        value = "NA"
                    require(row[field] == str(value), (tfm, key, field, row[field], value))
                pack = row["pack"]
                require(row["corpus"] == FIXTURES[source][0] and re.fullmatch("[0-9a-f]{64}", pack)
                        and pack != "0" * 64 and packs.setdefault(row["suite"], pack) == pack,
                        (tfm, key, "identity"))
                require(0 < float(row["reader_ms"]) <= float(row["total_ms"]) < math.inf and
                        0 < float(row["cpu_ms"]) < math.inf and
                        min(int(row["allocated"]), int(row["rss"])) > 0, (tfm, key, "metrics"))
            require(len(set(packs.values())) == 2, (path, "pack identity"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    audit(parser.parse_args().directory)
    print("Validated both runtimes, ten restore traces and 3,600 measured phase rows.")
