"""Offline REPO-INDEX-002/100M audit. Python 3.10+ standard library, no repository imports.

Run next to README.md, check.py, r1/*.json and catalogs/*.gic. Optionally pass the
result directory and a separate catalog directory. Only the two GICs are needed.
The 6,200 GIX bodies were checked at acquisition and are not re-attested here.
"""
import argparse
from bisect import bisect_right
from datetime import datetime
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
from random import Random
from struct import iter_unpack, pack

SOURCE = "b0650bb0a6442ec3ee7d8c1135a4a720939c9ffc"
DEFINITION = "b67ed0d4011813c22b8a38c81edb5e3c65bf765a10501a4120d584ab6f62aab0"
BINARIES = "f83f37ed85f662ca896674ed56cecdc3713cd0c8f82c6551f3bb7f6fd6b5210f"
RECORDS = "878437c5716ee736839552c11b89e6ef4a6d1f1871f0ecc24e4de801254d228a"
PINS = ("2660790c3ddabd5a32bfd861e2c113d12e03c0592af277b9675f6ac846909990",
        "da04e81550d167fca583853c19f9420477771c1f926d57bec250d60c0c8a74cb")
ORDERS = {64: (0, 1, 1, 0), 1000: (1, 0, 0, 1)}
TOTAL, BLOCK, PACK, MIB = 100_000_000, 500_000, 4_000, 1 << 20


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def read(path, limit):
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    need(len(data) <= limit, path.name + " length")
    return data


def token(rank, kind=0):
    first = (rank << 34) + kind
    mask = (1 << 64) - 1
    return pack(">4Q", first, mask-first, (rank * 0x9E3779B97F4A7C15) & mask, first ^ 0x3C6EF372FE94F82A)


def parse_gic(data, i):
    count = (200, 6000)[i]
    pin = bytes.fromhex(PINS[i])
    parent = bytes.fromhex(PINS[0]) if i else bytes(32)
    need(len(data) == 96 + 112*count and data[:64] ==
         pack("<8sHHHHI12x32s", b"CSIGEN01", 1, 64, i, 0, count, parent), "header or parent")
    need(data[-32:] == pin == sha256(data[:-32]).digest(), "GIC seal")
    start, seen, rows = 0, set(), []
    for level, suite, n, extra, packs, low, high, image in iter_unpack("<HHIII32s32s32s", data[64:-32]):
        end = start + n
        stop = (start//BLOCK + 1)*BLOCK
        need((level, suite, extra) == (1, 2, 0) and start < end <= stop <= TOTAL, "stable L1 range")
        need((low, high) == (token(start), token(end-1)) and image not in seen, "rank bounds or duplicate")
        seen.add(image)
        need(packs == (end-1)//PACK - start//PACK + 1, "PackTable")
        size = 96 + 62*n + 76*packs
        if i:
            # One more key adds another descriptor exactly when it starts a pack.
            need(size <= MIB and (end == stop or size + 62 + 76*(end % PACK == 0) > MIB), "split target")
        else:
            need(end == stop, "original block")
        rows.append((low, high, size))
        start = end
    total = sum(size for _, _, size in rows)
    need(start == TOTAL and total + len(data) <= 72*TOTAL, "storage budget")
    return rows, dict(catalog=PINS[i], segments=count, byteSum=total)


def workload(width):
    # Draw without replacement. Mark every fourth original draw absent BEFORE sorting.
    rng, ranks = Random(145), {}
    while len(ranks) < width:
        rank = rng.getrandbits(27)
        if rank < TOTAL and rank not in ranks:
            ranks[rank] = len(ranks) % 4 == 3
    keys, witness, requests = sha256(), sha256(), []
    for rank, absent in sorted(ranks.items()):
        key = token(rank, int(absent))
        requests.append((key, absent))
        keys.update(key)
        witness.update(key + (b"\x00" if absent else b"\x01"))
        if not absent:
            owner, ordinal = divmod(rank, PACK)
            witness.update(token(owner, 2) + token(owner, 3))
            witness.update(pack("<QI", 168 + 61*PACK, PACK))
            witness.update(pack("<IQIIIH", ordinal, 64+ordinal, 1, 1, 0x527D5351, 0))
    return requests, dict(count=width, hits=width-width//4, keys=keys.hexdigest(), digest=witness.hexdigest())


def coverage(rows, probes):
    starts = [low for low, _, _ in rows]
    hits, misses, gaps = set(), set(), 0
    for key, absent in probes:
        j = bisect_right(starts, key) - 1
        if j < 0 or key > rows[j][1]:
            need(absent, "positive key outside catalog")
            gaps += 1
        else:
            (misses if absent else hits).add(j)
    opened = hits | misses
    details = dict(hit_images=len(hits), mixed_images=len(hits & misses), miss_only=len(misses-hits),
                   miss_only_bytes=sum(rows[j][2] for j in misses-hits), gap_queries=gaps)
    return dict(opens=len(opened), bytes=sum(rows[j][2] for j in opened),
                resident=max((rows[j][2] for j in opened), default=0)), details


def records(root):
    # Bind even the timing observations. Allow checkout CRLF translation of text only.
    names = ["README.md", "check.py", "r1/preflight.json"]
    for width in ORDERS:
        names += [f"r1/{width}.json", *(f"r1/{width}-{i}.json" for i in range(4))]
    h, files = sha256(), {}
    for name in sorted(names):
        data = read(root/name, 65536).replace(b"\r\n", b"\n")
        h.update(name.encode("ascii") + b"\0" + sha256(data).digest())
        files[name] = data
    need(h.hexdigest() == RECORDS, "acquisition files changed")
    return ({Path(k).stem: json.loads(v) for k, v in files.items() if k.endswith(".json")},
            {k: sha256(files[k]).hexdigest() for k in ("README.md", "check.py")})


def stamp(value):
    need(value.endswith("+00:00"), "UTC timestamp")
    return datetime.fromisoformat(value)


def metadata(rec, mode, serial, pins, previous):
    start, end = stamp(rec["startedUtc"]), stamp(rec["finishedUtc"])
    need((previous is None or previous <= start) and 0 < (end-start).total_seconds() <=
         (100 if mode == "preflight" else 120), "run order or time cap")
    run = f"REPO-INDEX-002/RUN-{start:%Y%m%d}-{serial}-{SOURCE[:7]}-linux-x64"
    need(rec["commit"] == SOURCE and rec["dirty"] is False and rec["experiment"] == "REPO-INDEX-002"
         and rec["issues"] == [145] and rec["runId"] == run and rec["sequence"] == serial
         and rec["diagnosticPins"] == pins and rec["raw"] == mode + ".json", "run provenance")
    for key, pin in (("sourceSha256", DEFINITION), ("binariesSha256", BINARIES)):
        need(sha256(json.dumps(rec[key], sort_keys=True).encode()).hexdigest() == pin, key)
    need(rec["definitionSha256"] == DEFINITION and rec["cpuSet"] == [3, 4]
         and rec["engine"] == "Release JIT, DOTNET_TieredCompilation=0"
         and rec["heap"] == "30000000" and rec["sdk"] == "11.0.101", "controls")
    return start, end


def measure(row, expected, index, layout, previous, end):
    need((row["index"], row["layout"]) == (index, layout), "layout order")
    start, stop = stamp(row["startedUtc"]), stamp(row["finishedUtc"])
    need(previous <= start < stop <= end, "observation interval")
    w = row["worker"]
    for k, v in expected.items():
        need(w[k] == v, k)
    need(0 < w["resident"] <= w["maximumResidentBytes"] <= w["budget"] == 64*MIB, "active image cap")
    before, after = w["start"], w["finish"]
    for sample in (before, after):
        need(0 < sample["managed"] <= 768*MIB and 0 < sample["rss"] <= sample["peak"], "memory counters")
    need(all(0 <= before[k] <= after[k] for k in ("major", "minor", "peak")), "faults or peak")
    peak = max(after["peak"], w["exitPeak"])
    need(0 < w["exitPeak"] and peak <= 1024*MIB, "worker RSS cap")
    times = (w["open"], w["batch"])
    for t in times:
        need(all(isfinite(t[k]) and t[k] >= 0 for k in ("ms", "cpuMs", "allocated"))
             and t["ms"] > 0, "phase counters")
    ms, cpu, alloc = (sum(t[k] for t in times) for k in ("ms", "cpuMs", "allocated"))
    need(ms <= (stop-start).total_seconds()*1000, "worker time")
    return stop, (w["bytes"], ms, cpu, alloc, peak)


def barrier(original, split):
    need(original[0] >= 2*split[0] and original[1] >= 2*split[1], "2x paired threshold")


def verify(root, catalogs):
    raw, pins = records(root)
    rec = raw["preflight"]
    _, previous = metadata(rec, "preflight", "011", pins, None)
    assembly = rec["binariesSha256"]["ChunkShift.Repository.dll"]
    inventories = []
    for i, pin in enumerate(PINS):
        data = read(catalogs / (pin + ".gic"), MIB)
        rows, inv = parse_gic(data, i)
        need(inv == rec["verified"][i] and len(rec["verified"]) == 2, "recorded preflight totals")
        inventories.append(rows)
        print(f"layout {i}: {len(rows)} GIXs + {len(data)} catalog B, {(inv['byteSum']+len(data))/TOTAL:.8f} B/key")
    for n, serial in ((64, "012"), (1000, "013")):
        rec = raw[str(n)]
        cursor, previous = metadata(rec, str(n), serial, pins, previous)
        queries, answers = workload(n)
        print(f"{n} queries, {answers['hits']} hits, {n-answers['hits']} misses")
        predictions = []
        for i, rows in enumerate(inventories):
            io, misses = coverage(rows, queries)
            predictions.append(dict(answers, **io, catalog=PINS[i], catalogBytes=96+112*len(rows),
                                    repositorySha256=assembly, maximumResidentBytes=max(s for _, _, s in rows)))
            print(f"  layout {i}: {io['opens']} images, {io['bytes']} B, {misses}")
        pair = {}
        need(len(rec["cases"]) == 4, "incomplete block")
        for j, i in enumerate(ORDERS[n]):
            row = rec["cases"][j]
            need(row == raw[f"{n}-{j}"], "observation copy")
            cursor, pair[i] = measure(row, predictions[i], j, i, cursor, previous)
            print("  #%d layout %d: %.4f ms, %.3f CPU ms, %d allocated B, %d peak B" % (j, i, *pair[i][1:]))
            if j % 2:
                a, b = pair[0], pair[1]
                barrier(a, b)
                print(f"  pair {1+j//2}: original / split = {a[0]/b[0]:.3f}x image B, {a[1]/b[1]:.3f}x time")
                pair.clear()
    print("PASS: both pairs at both widths. Recorded preflight only. No GIX bodies or pack payloads audited.")


def controls(root, catalogs):
    from copy import deepcopy
    from datetime import timedelta

    def reject(action):
        try:
            action()
        except ValueError:
            return
        raise ValueError("negative control accepted")

    gic = read(catalogs / (PINS[0]+".gic"), MIB)
    reject(lambda: parse_gic(gic[:-1], 0))
    reject(lambda: parse_gic(gic[:80] + bytes([gic[80] ^ 1]) + gic[81:], 0))
    rows, _ = parse_gic(gic, 0)
    _, m = coverage(rows, [(token(1, 1), True), (token(BLOCK-1, 1), True)])
    need((m["miss_only"], m["gap_queries"]) == (1, 1), "range vs gap")
    raw, _ = records(root)
    row = raw["64-0"]
    start, stop = stamp(row["startedUtc"]), stamp(row["finishedUtc"])
    queries, response = workload(64)
    expected = dict(response, **coverage(rows, queries)[0])
    for key, wrong in (("digest", "0"*64), ("keys", "0"*64), ("hits", 64), ("opens", 42),
                       ("bytes", 0), ("budget", 128*MIB), ("exitPeak", 1024*MIB+1)):
        altered = deepcopy(row)
        altered["worker"][key] = wrong
        reject(lambda: measure(altered, expected, 0, 0, start, stop))
    reject(lambda: measure(row, expected, 0, 1, start, stop))
    reject(lambda: measure(row, expected, 0, 0, start+timedelta(seconds=1), stop))
    barrier((200, 200), (100, 100))
    reject(lambda: barrier((199, 300), (100, 100)))
    reject(lambda: barrier((300, 199.9999), (100, 100)))
    print("PASS: corruption, range-gap, witness, order, budget and threshold controls")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", nargs="?", type=Path, default=Path(__file__).resolve().parent)
    cli.add_argument("--catalogs", type=Path)
    cli.add_argument("--self-test", action="store_true")
    args = cli.parse_args()
    directory = args.catalogs or args.root / "catalogs"
    try:
        verify(args.root, directory)
        if args.self_test:
            controls(args.root, directory)
    except (OSError, KeyError, ValueError, TypeError) as error:
        cli.exit(1, f"FAIL: {error}\n")
