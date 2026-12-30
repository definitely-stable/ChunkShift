"""Short paired frame-ordinal experiment, REPO-INDEX-005 run 007."""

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


def check_workspace(profile, size, memory):
    packs, n, copies = PROFILES[profile]
    capacity = min(n, size + min(copies, size))
    common = dict(capacity=capacity, matchBytes=capacity * 8, outputBytes=capacity * 104,
                  groupBytes=packs * 4)
    require(set(memory) == {"fused", "paired"}, "workspaces")
    for mode, step in (("fused", 4), ("paired", 8)):
        record = memory[mode]
        expected = dict(common, positionBytes=4 * capacity if mode == "fused" else 0,
                        targetBytes=8 * capacity if mode == "paired" else 0)
        allocated = record["allocated"]
        require(record == dict(expected, allocated=allocated) and type(allocated) is int
                and allocated >= (112 + step) * capacity + 4 * packs, f"{profile}/{size} {mode} workspace")
    require(memory["paired"]["allocated"] - memory["fused"]["allocated"] == 4 * capacity,
            f"{profile}/{size} constructor allocation delta")


def audit_profile(profile, item):
    old, stamp = reference(profile)
    m = item["measured"]
    require(item["reference"] == stamp and item["source"] == old["source"], f"{profile} reference")
    for k in ("observed", "sizes", "budget", "initial", "final", "orders"):
        require(m[k] == old["measured"][k], f"{profile} {k}")
    require(m["checks"] == 108 and type(m["frequency"]) is int and m["frequency"] > 0,
            f"{profile} checks or clock")
    require(set(m["cases"]) == set(m["memory"]) == set(old["oracle"]), f"{profile} sizes")
    for q, cases in m["cases"].items():
        check_workspace(profile, int(q), m["memory"][q])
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


def audit(data):
    started = datetime.fromisoformat(data["startedUtc"])
    require(data["experiment"] == "REPO-INDEX-005" and data["issues"] == [145, 148]
            and not data["dirty"] and len(bytes.fromhex(data["commit"])) == 20
            and data["runId"] == f'REPO-INDEX-005/RUN-{started:%Y%m%d}-007-{data["commit"][:7]}-linux-x64',
            "run metadata")
    manifest = json.dumps(data["sourceSha256"], sort_keys=True).encode()
    require(sha256(manifest).hexdigest() == data["definitionSha256"]
            and len(bytes.fromhex(data["scaleSha256"])) == 32, "source manifest")
    require(set(data["profiles"]) == set(REFERENCES), "profile set")
    for profile, item in data["profiles"].items():
        audit_profile(profile, item)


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


def report(data):
    for name, item in data["profiles"].items():
        m = item["measured"]
        unit = 1000 / m["frequency"]
        print(name, "A, fused B, paired B in ms, fused/paired medians (total, post, group, resolve), wins, screen")
        for q, cases in m["cases"].items():
            memory = m["memory"][q]
            print(q, "constructor bytes (fused, paired)", memory["fused"]["allocated"], memory["paired"]["allocated"])
            for label, case in cases.items():
                ms = [unit * median(s["total"] for s in case[mode]) for mode in MODES]
                comparisons = [median(ratios(case, k)) for k in ("total", "post", "group", "resolve")]
                print(q, f"{label:7}", *(f"{v:7.3f}" for v in ms + comparisons),
                      sum(v > 1 for v in ratios(case)), screen(case))
        for mode in MODES:
            values = [t["allocated"] for cases in m["cases"].values() for c in cases.values() for t in c[mode]]
            print(mode, "bytes per call (min, median, max)", min(values), median(values), max(values))


def run(root, scale):
    root.mkdir(parents=True, exist_ok=False)
    source = scale / "results.json"
    baseline = json.loads(source.read_bytes())
    audit_scale(baseline)
    data = metadata("REPO-INDEX-005", "007", [145, 148], [
        "LocationColumns.cs", "LocationProbe.cs", "V1Locations.cs", "Program.cs", "V1Scale.cs",
        "BoundedIndexCache.cs", "BatchChecks.cs", "ThresholdStudy.cs", "FanoutStudy.cs", "StageStudy.cs",
        "V1-ORDINALS.md", "V1-STAGES.md", "v1_ordinals.py", "v1_stages.py", "v1_stages_oracle.py",
        "v1_cache_oracle.py", "v1_fanout.py", "v1_fanout_oracle.py", "v1_threshold.py", "v1_threshold_oracle.py",
        "v1_locations_oracle.py", "v1_scale.py", "v1_scale_oracle.py", "v1_pack_verifier.py", "v1_zstd_window.py",
        "../csm-fixtures/blake3_reference.py"])
    require(not data["dirty"], "use a clean checkout for retained timing")
    data.update(scaleRun=baseline["runId"], scaleSha256=fingerprint(source), profiles={})
    for profile in REFERENCES:
        old, stamp = reference(profile)
        require(old["source"] == baseline["oracle"][profile], f"{profile} corpus mismatch")
        print(profile, "replaying independently verified requests", flush=True)
        measured = launch("v1-ordinals", profile, scale / profile)
        item = dict(reference=stamp, source=old["source"], measured=measured)
        audit_profile(profile, item)
        data["profiles"][profile] = item
    data["finishedUtc"] = datetime.now(timezone.utc).isoformat()
    audit(data)
    (root / "results.json").write_text(json.dumps(data, indent=2) + "\n")
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--audit", action="store_true", help="check the retained timings and their references")
    mode.add_argument("--scale", type=Path, help="directory generated by v1_scale.py")
    args = parser.parse_args()
    if args.audit:
        data = json.loads((args.directory / "results.json").read_bytes())
        audit(data)
    else:
        data = run(args.directory.resolve(), args.scale.resolve())
    report(data)
    print("ordinal checks passed")
