"""Frozen block-level summaries for SCAN-007. Never pool suites, files or topologies."""
import math
import random
from statistics import median


def require(condition):
    if not condition:
        raise ValueError("incomplete or invalid SCAN-007 observations")


def describe(values):
    data = sorted(v for v in values if v is not None)
    if not data:
        return {"n": 0}
    return dict(n=len(data), median=median(data), p95=data[math.ceil(0.95 * len(data)) - 1])


def paired(values):
    require(len(values) == 10 and all(math.isfinite(x) and x > 0 for x in values))
    rng = random.Random(20261230)
    # One value is the ratio for a complete block with a matching K=1 arm.
    boot = sorted(median(values[rng.randrange(10)] for _ in range(10)) for _ in range(10_000))
    return dict(median=median(values), low=boot[249], high=boot[9749], ratios=values)


def metrics(row):
    t = row["timing"]
    gib = sum(f["Bytes"] for f in row["files"]) / 2**30
    require(gib == 0.25 and len(t["firstUs"]) == len(row["files"]))
    require(all(math.isfinite(x) and x > 0 for x in (
        t["seconds"], t["cpuSeconds"], t["allocationDelta"], t["peak"], t["rss"], t["idle"], *t["firstUs"])))
    require(len(t["collections"]) == 3 and min(t["collections"]) >= 0)
    require((t["lohLastGc"] is None) == (t["lastGcIndex"] == 0))
    return dict(gibPerS=gib / t["seconds"], wallSPerGiB=t["seconds"] / gib, cpuSPerGiB=t["cpuSeconds"] / gib,
                firstUs=min(t["firstUs"]), lastFirstUs=max(t["firstUs"]), allocated=t["allocationDelta"],
                gc0=t["collections"][0], gc1=t["collections"][1], gc2=t["collections"][2],
                lohLastGc=t["lohLastGc"], peak=t["peak"], rss=t["rss"], idle=t["idle"],
                inputBytes=sum(f["Bytes"] for f in row["files"]), chunks=sum(f["Chunks"] for f in row["files"]))


def summarize(samples, pilot):
    n = 1 if pilot else 10
    require(len(samples) == 16 * n)
    result = {}
    for suite in ("blake", "sha"):
        for topology in ("one", "eight"):
            lane = [r for r in samples if r["suite"] == suite and r["topology"] == topology]
            groups = {}
            for k in (1, 2, 4, 8):
                selected = sorted((r for r in lane if r["k"] == k), key=lambda r: r["block"])
                require([r["block"] for r in selected] == list(range(n)))
                groups[k] = [metrics(r) for r in selected]
            if pilot:
                continue
            summary = {}
            for k, data in groups.items():
                absolute = {m: describe([r[m] for r in data]) for m in data[0]}
                entry = dict(absolute=absolute)
                if k != 1:
                    ratios = {m: paired([x[m] / base[m] for x, base in zip(data, groups[1], strict=True)])
                              for m in ("gibPerS", "wallSPerGiB", "cpuSPerGiB")}
                    entry.update(ratios=ratios,
                                 throughput=ratios["gibPerS"]["median"] >= 1.05 and ratios["gibPerS"]["low"] > 1,
                                 protected=max(ratios[m]["high"] for m in ("wallSPerGiB", "cpuSPerGiB")) <= 1.05)
                summary[str(k)] = entry
            result[suite + "-" + topology] = summary
    if pilot:
        return dict(pilotOnly=True)
    for suite in ("blake", "sha"):
        primary, control = result[suite + "-one"]["4"], result[suite + "-eight"]["4"]
        result[suite + "-K4"] = dict(throughput=primary["throughput"], oneProtected=primary["protected"],
                                      eightProtected=control["protected"])
    return result
