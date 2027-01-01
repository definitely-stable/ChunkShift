"""Short fixed-key comparisons, REPO-INDEX-005 run 010."""

import argparse
from datetime import datetime, timezone
from functools import cache
from hashlib import sha256
import json
from pathlib import Path
from statistics import median

from v1_cache import replay
from v1_layouts_oracle import N, PACKS, batches, expected
from v1_scale import launch, metadata, require
from v1_threshold_oracle import _key

MODES = ("direct", "fused", "frame32", "frame16")
WIDTHS = (256, 64, 1024, 128, 512)
PARTIAL = {"spread32": 512, "stripes32": 1024, "spread48": 64}
SQUARE = [[(i + j) % 4 for j in (0, 1, 3, 2)] for i in range(4)]
ORDERS = SQUARE + SQUARE[1:] + SQUARE[:1]
SOURCES = [
    "V1-LAYOUTS.md", "Program.cs", "V1Scale.cs", "V1Locations.cs", "LayoutStudy.cs",
    "LocationColumns.cs", "LocationProbe.cs", "BoundedIndexCache.cs", "BatchChecks.cs",
    "v1_layouts.py", "v1_layouts_oracle.py", "v1_threshold_oracle.py", "v1_locations_oracle.py",
    "v1_cache.py", "v1_cache_oracle.py", "v1_scale.py", "v1_scale_oracle.py",
    "v1_pack_verifier.py", "v1_zstd_window.py", "../csm-fixtures/blake3_reference.py",
]


@cache
def signatures():
    """Recreate the common key and membership streams without reading packs."""
    corpus = {_key(i) for i in range(N)}
    require(len(corpus) == N, "expected unique keys")
    return {name: (len(keys), sha256(b"".join(keys)).hexdigest(),
                   sha256(b"".join(k + bytes([k in corpus]) for k in keys)).hexdigest())
            for name, keys in batches().items()}


@cache
def states(packs, policy):
    capacity = packs if policy == "warm" else packs // 2
    groups = [(p, N // packs) for p in range(packs)]
    budget = capacity * (168 + 64 * (N // packs))
    steps = [dict(groups=groups[:capacity])] + [dict(groups=groups)] * (1 + len(ORDERS))
    history = replay(steps, policy, budget)[1:]
    for state in history:
        held = list(map(int, state.pop("oldestFirst").split(",")))
        require(held == list(range(held[0], held[0] + capacity)), "non-contiguous simulated LRU")
        state["oldest"] = held[0]
    return budget, history


def check_trace(packs, policy, trace, replayed=None):
    budget, history = replayed if replayed is not None else states(packs, policy)
    require(trace["budget"] == budget and trace["pendingBytes"] == (4 * packs if policy == "resident" else 0),
            "cache budget or pending list")
    samples = trace["samples"]
    require(len(samples) == len(MODES) * len(history), "trace length")
    for step, order in enumerate([ORDERS[0], *ORDERS]):
        for position, side in enumerate(order):
            s = samples[step * len(MODES) + position]
            require((s["mode"], s["block"]) == (MODES[side], step - 1), "mode order")
            require(s["state"] == (history[step] if side else None), "cache accounting or order")
            t = s["timing"]
            fields = ("total", "search", "group", "resolve", "processAllocated")
            require(set(t) == set(fields) | {"allocated"}
                    and all(type(t[k]) is int and t[k] >= 0 for k in fields), "counters")
            require(t["search"] and t["resolve"] and (t["group"] == 0) == (side == 0)
                    and t["total"] == t["search"] + t["group"] + t["resolve"], "clock")
            if side and policy != "warm":
                require(t["allocated"] is None and t["processAllocated"] > 0, "async allocation")
            else:
                require(type(t["allocated"]) is int and t["allocated"] >= 0, "thread allocation")


def check_memory(packs, count, memory):
    require(set(memory) == set(MODES), "workspace set")
    base = memory["fused"]["allocated"]
    require(type(base) is int and base >= 116 * count + 4 * packs, "constructor")
    for mode in MODES:
        extra = 4 * count if mode == "frame32" else 0
        target = 0 if mode in ("direct", "fused") else 4 * count + extra
        require(memory[mode] == dict(capacity=count, matchBytes=8 * count, outputBytes=104 * count,
                                     groupBytes=4 * packs, positionBytes=0 if target else 4 * count,
                                     targetBytes=target, allocated=base + extra), "workspace size")


def audit_profile(packs, item):
    oracle, m = item["oracle"], item["measured"]
    source = oracle["observed"]
    require(source == m["observed"] and source == dict(
        packs=packs, locations=N, decodedBytes=8 * N, zstdFrames=0, physicalBytes=168 * packs + 68 * N,
        mapSha256=source["mapSha256"]) and len(bytes.fromhex(source["mapSha256"])) == 32, "pack projection")
    require(m["sizes"] == dict(keys=N, copies=0, packs=packs, keyBytes=32 * N, referenceBytes=8 * N,
                               parentBytes=0, coordinateBytes=24 * N, tableBytes=88 * packs), "column sizes")
    require(m["checks"] == 108 and type(m["frequency"]) is int and m["frequency"] > 0
            and m["modes"] == list(MODES) and m["orders"] == ORDERS, "validation, clock or schedule")
    require(list(m["cases"]) == list(oracle["cases"]) == list(PARTIAL), "workload set")
    for label, case in m["cases"].items():
        ref = oracle["cases"][label]
        require(case["projection"] == ref, "physical result or grouping")
        count, query, logical = signatures()[label]
        require(ref["querySha256"] == query and ref["logicalSha256"] == logical, "logical input or result")
        answer = ref["answer"]
        require(answer == dict(queries=count, hits=3 * count // 4, locations=3 * count // 4, packs=packs,
                               indexBytes=168 * packs + 60 * N, cacheBytes=168 * packs + 64 * N,
                               resultSha256=answer["resultSha256"]), "answer sizes")
        require(0 < ref["minRows"] <= answer["hits"] / packs <= ref["maxRows"] <= N // packs
                and all(len(bytes.fromhex(d)) == 32 for d in (ref["countsSha256"], answer["resultSha256"])),
                "group coverage or digest")
        check_memory(packs, count, case["memory"])
        policies = ["warm", "lru", "resident"] if PARTIAL[label] == packs else ["warm"]
        require(list(case["traces"]) == policies, "cache traces")
        for policy, trace in case["traces"].items():
            check_trace(packs, policy, trace)


def audit(data):
    started = datetime.fromisoformat(data["startedUtc"])
    require(data["experiment"] == "REPO-INDEX-005" and data["issues"] == [145, 148]
            and data["dirty"] is False and len(bytes.fromhex(data["commit"])) == 20
            and data["runId"] == f'REPO-INDEX-005/RUN-{started:%Y%m%d}-010-{data["commit"][:7]}-linux-x64',
            "run metadata")
    manifest = json.dumps(data["sourceSha256"], sort_keys=True).encode()
    require(set(data["sourceSha256"]) == set(SOURCES)
            and sha256(manifest).hexdigest() == data["definitionSha256"], "source manifest")
    profiles = data["profiles"]
    require(set(WIDTHS) == set(PACKS) and list(profiles) == [str(p) for p in WIDTHS], "layout sequence")
    for name, item in profiles.items():
        audit_profile(int(name), item)
    for label in PARTIAL:
        digests = {p["oracle"]["cases"][label]["answer"]["resultSha256"] for p in profiles.values()}
        require(len(digests) == len(WIDTHS), "expected distinct physical addresses")

def samples(trace, mode):
    return [s["timing"] for s in trace["samples"] if s["block"] >= 0 and s["mode"] == mode]


def ratios(control, candidate, field="total"):
    return [a[field] / b[field] for a, b in zip(control, candidate, strict=True)]


def screen(values):
    for series, mark in ((values, "+"), ([1 / t for t in values], "-")):
        if len(series) == 8 and median(series) >= 1.10 and sum(v > 1 for v in series) >= 7:
            return mark
    return "?"


def describe(values):
    return (f"{median(values):.3f} [{min(values):.3f}, {max(values):.3f}] "
            f"{sum(x > 1 for x in values)}/{len(values)} {screen(values)}")


def aggregate(traces, left, right):
    pairs = [ratios(samples(trace, left), samples(trace, right)) for trace in traces]
    values = [r for pair in pairs for r in pair]
    marks = [screen(pair) for pair in pairs]
    return dict(speedup=median(values), change=median(100 * (1 / r - 1) for r in values),
                faster=sum(r > 1 for r in values), count=len(values),
                outcomes=[marks.count(mark) for mark in ("+", "-", "?")])


def report(data):
    print("P, workload, cache, ms per mode (A, B0, B1, B2), "
          "B0/B1 B0/B2 B1/B2 paired median [range] wins screen")
    families = {label: [] for label in (*PARTIAL, "warm", "lru", "resident")}
    io = {k: {"opens": 0, "indexBytes": 0} for k in ("lru", "resident")}
    for p in PACKS:
        m = data["profiles"][str(p)]["measured"]
        for label, item in m["cases"].items():
            for policy, trace in item["traces"].items():
                families[policy].append(trace)
                if policy == "warm":
                    families[label].append(trace)
                else:
                    for mode in MODES[1:]:
                        history = [s["state"] for s in trace["samples"] if s["mode"] == mode]
                        for field in io[policy]:
                            io[policy][field] += history[-1][field] - history[0][field]
                direct, fused, wide, compact = [samples(trace, mode) for mode in MODES]
                times = [1000 * median(t["total"] for t in row) / m["frequency"]
                         for row in (direct, fused, wide, compact)]
                print(p, label, policy, *(f"{v:.3f}" for v in times),
                      describe(ratios(fused, wide)), describe(ratios(fused, compact)),
                      describe(ratios(wide, compact)))
            if "resident" in item["traces"]:
                for mode in MODES[1:]:
                    a, b = [samples(item["traces"][k], mode) for k in ("lru", "resident")]
                    speed = ratios(a, b)
                    print(p, label, mode, "lru/resident", describe(speed),
                          "upper/lower starts", *(f"{median(speed[i::2]):.3f}" for i in range(2)))
    print("Half-budget totals after warmup", io)
    print("Family, control/candidate, speedup, candidate time change, faster pairs, win/loss/unresolved")
    for group, traces in families.items():
        for i, j in ((1, 0), (2, 0), (3, 0), (1, 2), (1, 3), (2, 3)):
            s = aggregate(traces, MODES[i], MODES[j])
            print(group, f"{MODES[i]}/{MODES[j]}", f'{s["speedup"]:.3f}', f'{s["change"]:+.2f}%',
                  f'{s["faster"]}/{s["count"]}', *s["outcomes"])


def run(root):
    root.mkdir(parents=True, exist_ok=False)
    data = metadata("REPO-INDEX-005", "010", [145, 148], SOURCES)
    require(not data["dirty"], "use a clean checkout for retained timing")
    data["profiles"] = {}
    for p in WIDTHS:
        name = f"layout{p}"
        path = root / name
        require(launch("v1-scale", "prepare", name, path) == dict(packs=p, locations=N), name)
        oracle = expected(path, p)
        print(name, "verified by Python", flush=True)
        measured = launch("v1-layouts", name, path)
        item = dict(oracle=oracle, measured=measured)
        audit_profile(p, item)
        data["profiles"][str(p)] = item
        print(name, "answers, schedules and cache states agree", flush=True)
    data["finishedUtc"] = datetime.now(timezone.utc).isoformat()
    audit(data)
    (root / "results.json").write_text(json.dumps(data, separators=(",", ":")) + "\n")
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--audit", action="store_true", help="check the retained run without generating packs")
    args = parser.parse_args()
    if args.audit:
        data = json.loads((args.directory / "results.json").read_bytes())
        audit(data)
    else:
        data = run(args.directory.resolve())
    report(data)
    print("layout checks passed")
