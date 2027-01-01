"""Short paired frame-ordinal experiment, REPO-INDEX-005 runs 007–009."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from statistics import median

import v1_stages
from v1_scale import PROFILES, REPO, audit as audit_scale, fingerprint, launch, metadata, require

REFERENCES = {"ceiling": "005", "mixed": "006"}
MODES = ("direct", "fused", "paired")
FIELDS = {"total", "search", "group", "resolve", "allocated"}


def reference(profile):
    seq = REFERENCES[profile]
    path = REPO / f"docs/research/results/data/REPO-INDEX-005-20261230-{seq}/results.json"
    data = json.loads(path.read_bytes())
    v1_stages.audit(data)
    return data["profiles"][profile], dict(runId=data["runId"], sha256=fingerprint(path))


def check_workspace(profile, size, memory, compact=False):
    packs, n, copies = PROFILES[profile]
    capacity = min(n, size + min(copies, size))
    common = dict(capacity=capacity, matchBytes=capacity * 8, outputBytes=capacity * 104,
                  groupBytes=packs * 4)
    require(set(memory) == {"fused", "paired"}, "workspaces")
    stride = 4 if compact else 8
    for mode, step in (("fused", 4), ("paired", stride)):
        record = memory[mode]
        expected = dict(common, positionBytes=4 * capacity if mode == "fused" else 0,
                        targetBytes=stride * capacity if mode == "paired" else 0)
        allocated = record["allocated"]
        require(record == dict(expected, allocated=allocated) and type(allocated) is int
                and allocated >= (112 + step) * capacity + 4 * packs, f"{profile}/{size} {mode} workspace")
    require(memory["paired"]["allocated"] - memory["fused"]["allocated"] == (stride - 4) * capacity,
            f"{profile}/{size} constructor allocation delta")


def audit_profile(profile, item, compact=False):
    old, stamp = reference(profile)
    m = item["measured"]
    require(item["reference"] == stamp and item["source"] == old["source"], f"{profile} reference")
    for k in ("observed", "sizes", "budget", "initial", "final", "orders"):
        require(m[k] == old["measured"][k], f"{profile} {k}")
    require(m["checks"] == 108 and type(m["frequency"]) is int and m["frequency"] > 0,
            f"{profile} checks or clock")
    require(set(m["cases"]) == set(m["memory"]) == set(old["oracle"]), f"{profile} sizes")
    for q, cases in m["cases"].items():
        check_workspace(profile, int(q), m["memory"][q], compact)
        oracle = old["oracle"][q]
        require(set(cases) == set(oracle), f"{profile}/{q} workloads")
        for label, case in cases.items():
            key = f"{profile}/{q}/{label}"
            expected = oracle[label]
            require(set(case) == set(expected).union(MODES)
                    and all(case[k] == v for k, v in expected.items()), f"{key} projection or groups")
            for mode in MODES:
                require(len(case[mode]) == len(m["orders"]), f"{key} {mode} repeats")
                for t in case[mode]:
                    require(set(t) == FIELDS and all(type(x) is int and x >= 0 for x in t.values()),
                            f"{key} {mode} counters")
                    require(t["search"] > 0 and t["resolve"] > 0
                            and (t["group"] == 0) == (mode == "direct")
                            and t["total"] == t["search"] + t["group"] + t["resolve"], f"{key} {mode} timing")


def first_run(path, data):
    raw = path.read_bytes()
    first = json.loads(raw)
    require("repeatOf" not in first and not first.get("compact"), "expected run 007")
    audit(first)
    for key in ("binariesSha256", "scaleSha256", "engine", "runtimes", "cpu", "limits"):
        require(data[key] == first[key], f"replicate {key}")
    return first, dict(runId=first["runId"], sha256=sha256(raw).hexdigest())


def audit(data, first_path=None):
    compact = data.get("compact", False)
    require(type(compact) is bool and not (compact and "repeatOf" in data), "layout")
    sequence = "009" if compact else "008" if "repeatOf" in data else "007"
    if first_path is not None:
        first, stamp = first_run(first_path, data)
        require(data.get("repeatOf") == stamp, "replicate source")
        for name in REFERENCES:
            require(data["profiles"][name]["measured"]["memory"] == first["profiles"][name]["measured"]["memory"],
                    f"{name} replicate workspace")
    elif sequence == "008":
        require(len(bytes.fromhex(data["repeatOf"]["sha256"])) == 32, "replicate digest")
    started = datetime.fromisoformat(data["startedUtc"])
    require(data["experiment"] == "REPO-INDEX-005" and data["issues"] == [145, 148]
            and not data["dirty"] and len(bytes.fromhex(data["commit"])) == 20
            and data["runId"] == f'REPO-INDEX-005/RUN-{started:%Y%m%d}-{sequence}-{data["commit"][:7]}-linux-x64',
            "run metadata")
    manifest = json.dumps(data["sourceSha256"], sort_keys=True).encode()
    require(sha256(manifest).hexdigest() == data["definitionSha256"]
            and len(bytes.fromhex(data["scaleSha256"])) == 32, "source manifest")
    require(set(data["profiles"]) == set(REFERENCES), "profile set")
    for profile, item in data["profiles"].items():
        audit_profile(profile, item, compact)


def ratios(case, field="total", reverse=False):
    def elapsed(t):
        return t["total"] - t["search"] if field == "post" else t[field]

    left, right = ("paired", "fused") if reverse else ("fused", "paired")
    return [elapsed(x) / elapsed(y) for x, y in zip(case[left], case[right], strict=True)]


def screen(case):
    for reverse, mark in ((False, "+"), (True, "-")):
        values = ratios(case, reverse=reverse)
        if median(values) >= 1.10 and sum(v > 1 for v in values) >= 5:
            return mark
    return "?"


def summary(cases):
    fields = ("search", "group", "resolve", "post", "total")
    values = {k: [r for c in cases for r in ratios(c, k)] for k in fields}
    times = values["total"]
    marks = [screen(c) for c in cases]
    return dict(speedups=[median(values[k]) for k in fields],
                changes=[median(100 * (1 / r - 1) for r in values[k]) for k in fields],
                wins=sum(v > 1 for v in times), pairs=len(times),
                outcomes=[marks.count(mark) for mark in ("+", "-", "?")])


def report(data):
    print("Paired layout", "UInt16 + UInt16" if data.get("compact") else "Int32 + Int32")
    families = {"original": [], "narrow": [], "mixed": []}
    for name, item in data["profiles"].items():
        m = item["measured"]
        unit = 1000 / m["frequency"]
        print(name, "A, fused B, paired B in ms, fused/paired medians (total, post, group, resolve), wins, screen")
        for q, cases in m["cases"].items():
            memory = m["memory"][q]
            print(q, "constructor bytes (fused, paired)", memory["fused"]["allocated"], memory["paired"]["allocated"])
            for label, case in cases.items():
                family = "original" if case["answer"]["packs"] == m["sizes"]["packs"] else "narrow"
                families["mixed" if name == "mixed" else family].append(case)
                ms = [unit * median(s["total"] for s in case[mode]) for mode in MODES]
                total = ratios(case)
                comparisons = [median(total)] + [median(ratios(case, k)) for k in ("post", "group", "resolve")]
                print(q, f"{label:7}", *(f"{v:7.3f}" for v in ms + comparisons),
                      sum(v > 1 for v in total), screen(case), f"[{min(total):.3f}, {max(total):.3f}]")
        for mode in MODES:
            values = [t["allocated"] for cases in m["cases"].values() for c in cases.values() for t in c[mode]]
            print(mode, "bytes per call (min, median, max)", min(values), median(values), max(values))
    print("Fused/paired and paired time change (%). Search, group, resolve, post, total.")
    families["all"] = [c for cases in families.values() for c in cases]
    for name, cases in families.items():
        stats = summary(cases)
        print(name, *(f"{v:.3f}" for v in stats["speedups"]),
              f'{stats["wins"]}/{stats["pairs"]}', "win/loss/unresolved", *stats["outcomes"])
        print(name, *(f"{v:+.2f}%" for v in stats["changes"]))


def run(root, scale, first_path, compact):
    root.mkdir(parents=True, exist_ok=False)
    source = scale / "results.json"
    baseline = json.loads(source.read_bytes())
    audit_scale(baseline)
    sequence = "009" if compact else "008" if first_path else "007"
    data = metadata("REPO-INDEX-005", sequence, [145, 148], [
        "LocationColumns.cs", "LocationProbe.cs", "V1Locations.cs", "Program.cs", "V1Scale.cs",
        "BoundedIndexCache.cs", "BatchChecks.cs", "ThresholdStudy.cs", "FanoutStudy.cs", "StageStudy.cs",
        "V1-ORDINALS.md", "V1-STAGES.md", "v1_ordinals.py", "v1_stages.py", "v1_stages_oracle.py",
        "v1_cache_oracle.py", "v1_fanout.py", "v1_fanout_oracle.py", "v1_threshold.py", "v1_threshold_oracle.py",
        "v1_locations_oracle.py", "v1_scale.py", "v1_scale_oracle.py", "v1_pack_verifier.py", "v1_zstd_window.py",
        "../csm-fixtures/blake3_reference.py"])
    require(not data["dirty"], "use a clean checkout for retained timing")
    data.update(scaleRun=baseline["runId"], scaleSha256=fingerprint(source), profiles={})
    if compact:
        data["compact"] = True
    if first_path:
        _, data["repeatOf"] = first_run(first_path, data)
    for profile in REFERENCES:
        old, stamp = reference(profile)
        require(old["source"] == baseline["oracle"][profile], f"{profile} corpus mismatch")
        print(profile, "replaying independently verified requests", flush=True)
        measured = launch("v1-compact" if compact else "v1-ordinals", profile, scale / profile)
        item = dict(reference=stamp, source=old["source"], measured=measured)
        audit_profile(profile, item, compact)
        data["profiles"][profile] = item
    data["finishedUtc"] = datetime.now(timezone.utc).isoformat()
    audit(data, first_path)
    (root / "results.json").write_text(json.dumps(data, indent=2) + "\n")
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--audit", action="store_true", help="check the retained timings and their references")
    mode.add_argument("--scale", type=Path, help="directory generated by v1_scale.py")
    variant = parser.add_mutually_exclusive_group()
    variant.add_argument("--repeat-of", type=Path, help="first run directory for a fresh-process repeat")
    variant.add_argument("--compact", action="store_true", help="compare two UInt16 fields against position-only B")
    args = parser.parse_args()
    reference_path = args.repeat_of / "results.json" if args.repeat_of else None
    if args.audit:
        if args.compact:
            parser.error("--audit reads the layout from the run, use --compact only with --scale")
        data = json.loads((args.directory / "results.json").read_bytes())
        audit(data, reference_path)
    else:
        data = run(args.directory.resolve(), args.scale.resolve(), reference_path, args.compact)
    report(data)
    print("ordinal checks passed")
