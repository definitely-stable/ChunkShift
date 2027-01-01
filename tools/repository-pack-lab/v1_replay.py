"""Short 1M replay for the three original ordinal comparisons, run 011."""

import argparse
from datetime import datetime, timezone
from functools import cache
from hashlib import sha256
import json
from pathlib import Path
from statistics import median

import v1_layouts as fixed
from v1_cache import replay
from v1_locations_oracle import _flip
from v1_ordinals import reference
from v1_scale import PROFILES, launch, metadata, require
from v1_stages_oracle import WINDOWS
from v1_threshold_oracle import _key

SOURCES = fixed.SOURCES + [
    "V1-REPLAY.md", "StageStudy.cs", "ThresholdStudy.cs", "FanoutStudy.cs", "v1_replay.py",
    "v1_ordinals.py", "v1_stages.py", "v1_stages_oracle.py", "v1_fanout.py", "v1_fanout_oracle.py",
    "v1_threshold.py",
]
WORK = {"stripes": (32_000, 1024), "p512": (32_000, 512), "p64": (48_000, 64)}


@cache
def controls(label):
    """Independently recover the keys, hit flags and the exact LRU after each block."""
    count, width = WORK[label]
    packs, n, _ = PROFILES["ceiling"]
    length, extra = divmod(n, packs)
    _, start, stop, origin = next(w for w in WINDOWS if w[0] == count)
    files = [(origin + 405 * i) % packs for i in range(width)]
    selected = []
    for i in range(width * length):
        p = files[i % width]
        ordinal = (start + i // width) % length
        key = _key(length * p + min(p, extra) + ordinal)
        if label == "stripes":
            require(start <= ordinal < stop, "stripe window")
            if key[0] % 8 not in (3, 4):
                continue
        selected.append(key)
        if len(selected) == count:
            break
    flagged = sorted(((_flip(k), 0) if i % 4 == 3 else (k, 1)) for i, k in enumerate(sorted(selected)))
    query = sha256(b"".join(k for k, _ in flagged)).hexdigest()
    logical = sha256(b"".join(k + bytes([hit]) for k, hit in flagged)).hexdigest()
    order = sorted(range(packs), key=lambda p: sha256(f"scale-v1/ceiling/{p}".encode()).digest())
    groups = [(p, length + (i < extra)) for p, i in enumerate(order)]
    touched = set(files)
    batch = [g for g in groups if order[g[0]] in touched]
    budget = packs * 168 + n * 64
    steps = [dict(groups=groups)] + [dict(groups=batch)] * (1 + len(fixed.ORDERS))
    history = replay(steps, "warm", budget)[1:]
    expected = [p for p, i in enumerate(order) if i not in touched] + [p for p, _ in batch]
    for state in history:
        require(list(map(int, state.pop("oldestFirst").split(","))) == expected, "warm subset order")
        state["oldest"] = expected[0]
    return query, logical, (budget, history)


def audit(data):
    old, stamp = reference("ceiling")
    started = datetime.fromisoformat(data["startedUtc"])
    require(data["experiment"] == "REPO-INDEX-005" and data["issues"] == [145, 148]
            and data["dirty"] is False and len(bytes.fromhex(data["commit"])) == 20
            and data["runId"] == f'REPO-INDEX-005/RUN-{started:%Y%m%d}-011-{data["commit"][:7]}-linux-x64',
            "run metadata")
    manifest = json.dumps(data["sourceSha256"], sort_keys=True).encode()
    require(set(data["sourceSha256"]) == set(SOURCES)
            and sha256(manifest).hexdigest() == data["definitionSha256"], "source manifest")
    m = data["measured"]
    require(data["reference"] == stamp and m["observed"] == old["source"]
            and m["sizes"] == old["measured"]["sizes"], "run 005 corpus")
    require(m["checks"] == 108 and type(m["frequency"]) is int and m["frequency"] > 0
            and m["modes"] == list(fixed.MODES) and m["orders"] == fixed.ORDERS
            and list(m["cases"]) == list(WORK), "checks, clock or schedule")
    for label, item in m["cases"].items():
        count, _ = WORK[label]
        query, logical, states = controls(label)
        oracle = old["oracle"][str(count)][label]
        require(item["projection"] == dict(oracle, querySha256=query, logicalSha256=logical),
                f"{label} original queries, answers and group counts")
        fixed.check_memory(1024, count, item["memory"])
        require(list(item["traces"]) == ["warm"], "warm only")
        fixed.check_trace(1024, "warm", item["traces"]["warm"], states)


def report(data):
    m = data["measured"]
    for label, item in m["cases"].items():
        rows = [fixed.samples(item["traces"]["warm"], mode) for mode in fixed.MODES]
        times = [1000 * median(t["total"] for t in row) / m["frequency"] for row in rows]
        print(label, "A B0 B1 B2 ms", *(f"{v:.3f}" for v in times))
        for control, candidate in [(1, 2), (1, 3), (2, 3)]:
            print(f"{fixed.MODES[control]}/{fixed.MODES[candidate]}",
                  fixed.describe(fixed.ratios(rows[control], rows[candidate])))


def run(directory, scale):
    directory.mkdir(parents=True, exist_ok=False)
    data = metadata("REPO-INDEX-005", "011", [145, 148], SOURCES)
    require(not data["dirty"], "use a clean checkout for retained timing")
    _, data["reference"] = reference("ceiling")
    data["measured"] = launch("v1-layouts", "ceiling", scale / "ceiling")
    data["finishedUtc"] = datetime.now(timezone.utc).isoformat()
    audit(data)
    (directory / "results.json").write_text(json.dumps(data, separators=(",", ":")) + "\n")
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--audit", action="store_true", help="check the retained timing and source")
    mode.add_argument("--scale", type=Path, help="directory generated by v1_scale.py")
    args = parser.parse_args()
    if args.audit:
        data = json.loads((args.directory / "results.json").read_bytes())
        audit(data)
    else:
        data = run(args.directory.resolve(), args.scale.resolve())
    report(data)
    print("original workload checks passed")
