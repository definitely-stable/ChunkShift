"""Count retained observations and calibration outcomes after audit.py."""
import argparse
from collections import Counter
import gzip
import json
from pathlib import Path
import statistics


def extra_metrics(path, hz):
    read, = [r for r in path["Reads"] if r["Method"] == "file"]
    batch = read["Ordinal"]
    ordinal = (batch["Elapsed"] - batch["Overhead"]) * 1e9 / hz / batch["Repeats"] / batch["Operations"]
    return dict(ordinalNs=ordinal, verifyAlloc=path["Verify"]["Allocated"],
                rebuildAlloc=path["Rebuild"]["Allocated"], rebuildCpu=path["Rebuild"]["Cpu100ns"])


def extra_pairs(cells):
    # Exploratory, after the runs. Same matching rule as the primary controls.
    pairs = {}
    for case in ("mixed", "dense"):
        for suite in ("blake3", "sha256"):
            ratios = {}
            for i in range(6):
                base = cells[case, suite, i, "p0"]
                for key, value in cells[case, suite, i, "raw"].items():
                    ratios.setdefault(key, []).append(value / base[key])
            pairs[case + "/" + suite] = {
                k: [statistics.median(v), min(v), max(v)] for k, v in ratios.items()
            }
    return pairs


def cold_pairs(opens):
    ranges = {}
    for key, observations in opens.items():
        if len(observations) != 6:
            raise ValueError(f"Unpaired mmap measurements for {key}")
        ranges[key] = [statistics.median(observations), min(observations), max(observations)]
    return ranges


def count(folder, summaries):
    stats = Counter()
    manifest = json.loads((folder / "manifest.json").read_text())
    summary_file = folder / "summary.json" if summaries is None else summaries / (manifest["engine"] + ".json")
    summary = json.loads(summary_file.read_text())
    for key in ("run_id", "raw_sha256"):
        if summary[key] != manifest[key]:
            raise ValueError(f"Summary belongs to a different run ({key})")
    durations = []
    cells = {}
    opens = {}
    with gzip.open(folder / "raw.jsonl.gz", "rt", encoding="utf-8") as lines:
        for line in lines:
            row = json.loads(line)
            data = row["data"]
            kind = row["spec"][0]
            stats[kind] += 1
            if kind == "micro":
                for batch in data["Micro"]:
                    durations.append(batch["Elapsed"] * 1000 / data["Host"]["Frequency"])
                    stats["controls"] += 1
                continue
            if "Path" not in data:
                continue
            path = data["Path"]
            if kind == "path":
                _, index, case, suite, target, lane = row["spec"]
                first = {r["Method"]: r["FirstOpen"]["Elapsed"] for r in path["Reads"]}
                if "mmap" in first:
                    # Each pair is from one process with a shared clock.
                    key = f"{case}/{suite}/{target}/{lane}"
                    opens.setdefault(key, []).append(first["mmap"] / first["file"])
                if case in ("dense", "mixed") and target == 32 and lane in ("raw", "p0"):
                    cells[case, suite, index, lane] = extra_metrics(path, data["Host"]["Frequency"])
            # ProcessPeak is the last process snapshot. The OS estimate can
            # fall below an earlier sample, so also retain the largest one.
            snapshots = [path["Write"]["PeakWorkingSet"], path["BeforeRebuildPeak"], path["RebuildPeak"]]
            snapshots.extend(read["Memory"][key] for read in path["Reads"] for key in ("OpenPeak", "RestorePeak"))
            last = path["ProcessPeak"]
            difference = max(0, max(snapshots) - last)
            stats[kind + "PeakFalls"] += difference > 0
            stats[kind + "MaxFall"] = max(stats[kind + "MaxFall"], difference)
            stats[kind + "LastPeak"] = max(stats[kind + "LastPeak"], last)
            stats[kind + "MaxPeak"] = max(stats[kind + "MaxPeak"], last, *snapshots)
            for read in path["Reads"]:
                stats["access"] += 1
                stats["observations"] += len(read["RandomTicks"])
                stats[kind + "Records"] += len(read["RandomTicks"])
                stats["pageCold"] += read["Cache"]["Outcome"] == "page-cold"
                stats["warm"] += read["WarmCache"]["Outcome"] == "fully-resident"
                if "Parse" in read:
                    if kind == "path":  # Size-only workers have no timed observations.
                        for part in ("Tail", "Parse"):
                            batch = read[part]
                            short = batch["Total"]["Elapsed"] * 1000 / data["Host"]["Frequency"] < 20
                            stats[part + "Capped"] += batch["Capped"]
                            stats[part + "Measured"] += 1
                            stats[part + "Under"] += short
                            stats[part + "ShortAndCapped"] += short and batch["Capped"]
                    files = len(path["Write"]["Counts"])
                    stats["shortTail"] += read["TailReadCalls"] - files
                    stats["shortOpen"] += read["OpenReadCalls"] - 3 * files
            for transfer in path["Transfers"]:
                if transfer["Copy"]:
                    stats["copies"] += 1
                    stats["copiedFrames"] += transfer["CopiedFrames"]
                    stats["copiedBytes"] += transfer["CopiedBytes"]
                    stats["sourceDecodes"] += transfer["SourceDecodes"]
                    stats["transferCodecCalls"] += transfer["Encodes"] + transfer["Decodes"]
                    stats["verifyDecodes"] += transfer["VerifyDecodes"]
    widths = [item["ratios"]["ns"] for item in summary["ratios"] if item["key"][3] == "Fixed24"]
    stats.update(inconclusiveWidth=sum(lo <= 1 <= hi for _, lo, hi in widths),
                 widthComparisons=len(widths), below40=sum(d < 40 for d in durations),
                 below20=sum(d < 20 for d in durations))
    return dict(engine=manifest["engine"], **stats, minDuration=min(durations),
                medianDuration=statistics.median(durations), rawOverP0=extra_pairs(cells),
                firstSetMmapOverFile=cold_pairs(opens))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--summaries", type=Path, help="directory with jit.json and aot.json from audit.py")
    parser.add_argument("folders", type=Path, nargs="+")
    args = parser.parse_args()
    for folder in args.folders:
        print(json.dumps(count(folder, args.summaries)))
