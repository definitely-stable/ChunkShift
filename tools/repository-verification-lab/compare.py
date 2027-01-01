"""Evaluate the predeclared REPO-VERIFY-002 rules across both sample sets."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
from statistics import median

import audit


def compare(original, reused):
    series = audit.load(original), audit.load(reused)
    before, after = (s[0] for s in series)
    audit.require(before.keys() == after.keys(), "reader coverage")
    a, b = (json.loads((d / "manifest.json").read_text()) for d in (original, reused))
    for key in ("sdk", "hardware", "environment", "packages_props_sha256", "mode"):
        audit.require(a[key] == b[key], key)
    audit.require(a["integration"]["stack"] == b["integration"]["stack"], "stack revision")
    for left, right in zip(a["runs"], b["runs"], strict=True):
        for field in ("runtime", "mode", "frame_lengths"):
            audit.require(left[field] == right[field], field)
    for tfm, rows in series[0][1].items():
        for left, right in zip(rows, series[1][1][tfm], strict=True):
            for field in left:
                if not field.endswith("_ns"):
                    audit.require(left[field] == right[field], (tfm, field))

    gains = defaultdict(list)
    hot = defaultdict(list)
    for key in sorted(before):
        g0, g1 = before[key], after[key]
        for request in g0:
            # Pack IDs (and therefore PackDigests) are fresh on each run.
            for field in ("format", "suite", "phase", "corpus_sha256", "sample", "lane", "position",
                          "readers", "requests", "logical_bytes", "pack_read_bytes", "verified_bytes",
                          "avoided_bytes", "entries", "retained_bytes", "physical_bytes", "hits"):
                audit.require(g0[request][field] == g1[request][field], (key, request, field))
        for phase in ("first", "mixed"):
            old, new = (median(audit.samples(g, "C", [phase], "alloc_bytes")) for g in (g0, g1))
            gains[key[0], phase].append(1 - new / old)
        for group in (g0, g1):
            hot[key[:2]].append(max(audit.ratio(group, ctl, ["hot"], field)
                                    for ctl in "BD" for field in ("wall_ms", "cpu_ms")))

    print("Both series agree on all non-timing ordinal and semantic reader fields.")
    for name, changes in gains.items():
        print(*name, "allocation decrease (min, median, max)",
              *(f"{v:.2%}" for v in (min(changes), median(changes), max(changes))))
    for name, values in hot.items():
        print(*name, "hot", "ADOPT opt-in" if max(values) <= .90 else "DEFER",
              "worst ratio", f"{max(values):.4f}")
    worst = min(map(min, gains.values()))
    print("Detached witness recycling", "ADOPT" if worst >= .2 else "REJECT",
          "worst allocation gain", f"{worst:.2%}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path)
    parser.add_argument("reused", type=Path)
    args = parser.parse_args()
    compare(args.original, args.reused)
