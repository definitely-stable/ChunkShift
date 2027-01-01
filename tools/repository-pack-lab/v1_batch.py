"""Paired sorted merge and adaptive BatchLocate study, REPO-INDEX-005."""

import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path

from v1_cache import NAMES, replay
from v1_cache_oracle import expected_batches
from v1_scale import PROFILES, audit as audit_scale, fingerprint, launch, metadata, require, validate_projection


def audit_profile(name, item):
    measured = item["measured"]
    packs, count, copies = PROFILES[name]
    require(item["source"] == measured["observed"] and measured["checks"] == 105, "source or edge cases")
    validate_projection(name, measured["observed"])
    sizes = measured["sizes"]
    require(sizes["keys"] == count - copies and sizes["packs"] == packs and sizes["copies"] == copies and
            sizes["keyBytes"] == 32 * (count - copies) and sizes["referenceBytes"] == count * 8 and
            sizes["parentBytes"] == copies * 4 and sizes["coordinateBytes"] == count * 24 and
            sizes["tableBytes"] >= 76 * packs, "column layout")
    cases = {"1", "2", "8", "32", "128", "1000", "hit128", "miss128"}
    if count >= 10_000:
        cases.add("10000")
    require(set(measured["cases"]) == set(item["oracle"]) == cases, "case set")
    for label, probe in measured["cases"].items():
        key = f"{name}/{label}"
        independent = item["oracle"][label]
        answer = probe["answer"]
        require(answer == independent["answer"], f"{key} full projection")
        q = int(label) if label.isdigit() else 128
        hits = 128 if label == "hit128" else 0 if label == "miss128" else q - q // 4
        require(answer["queries"] == q and answer["hits"] == hits and
                len(bytes.fromhex(answer["resultSha256"])) == 32, f"{key} key count or digest")
        expected_slots = min(count, q + min(q, copies))  # at most two copies in these fixtures
        require(probe["capacity"] == expected_slots and hits <= answer["locations"] <= min(2 * hits, expected_slots),
                f"{key} scratch or copy count")
        if not copies:
            require(answer["locations"] == hits, f"{key} unexpected copy")
        require(probe["sparse"] == (1 < q <= (count - copies) // 32), f"{key} dispatch")
        require(probe["sparseGrouping"] == (answer["locations"] <= packs // 32), f"{key} grouping")
        groups = independent["groups"]
        ids = [p for p, _ in groups]
        total = sum(n for _, n in groups)
        require(ids == sorted(set(ids)) and len(ids) == answer["packs"] <= min(hits * 2, packs, 64) and
                all(0 <= p < packs and count // packs <= n <= (count + packs - 1) // packs for p, n in groups)
                and answer["indexBytes"] == 168 * len(ids) + 60 * total
                and answer["cacheBytes"] == 168 * len(ids) + 64 * total, f"{key} pack groups")
        modes = {"direct", "warm"}
        if q in (32, 1000):
            modes.add("empty")
        require(set(probe["modes"]) == modes, f"{key} modes")
        for mode, cell in probe["modes"].items():
            repeats = 1 if mode == "empty" else 4
            if mode == "direct":
                require(cell["initialFill"] is None, "direct opened an index")
            else:
                require(cell["initialFill"] == replay([independent], "lru", 4 << 20)[0], f"{key} {mode} cache")
                require(cell["initialFill"]["resident"] == answer["cacheBytes"], "incomplete fill")
            for algorithm in ("mergeUs", "adaptiveUs"):
                samples = cell[algorithm]
                require(len(samples) == 4 and all(len(row) == repeats and
                        all(math.isfinite(x) and x >= 0 for x in row) and sum(row) > 0 for row in samples),
                        f"{key} {mode} {algorithm} timings")


def audit(data):
    require(set(data["profiles"]) == set(NAMES), "profiles")
    for name in NAMES:
        audit_profile(name, data["profiles"][name])


def run(root, scale):
    root.mkdir(parents=True, exist_ok=False)
    source = scale / "results.json"
    baseline = json.loads(source.read_text())
    audit_scale(baseline)
    data = metadata("REPO-INDEX-005", "001", [145, 148], [
        "LocationColumns.cs", "LocationProbe.cs", "V1Locations.cs", "Program.cs", "V1Scale.cs",
        "BoundedIndexCache.cs", "BatchChecks.cs", "BatchStudy.cs", "V1-BATCH.md", "v1_batch.py",
        "v1_cache.py", "v1_cache_oracle.py", "v1_locations_oracle.py", "v1_scale.py", "v1_scale_oracle.py",
        "v1_pack_verifier.py", "v1_zstd_window.py", "../csm-fixtures/blake3_reference.py"])
    data.update(scaleRun=baseline["runId"], scaleSha256=fingerprint(source), profiles={})
    for name in NAMES:
        path = scale / name
        oracle = expected_batches(path, name)
        measured = launch("v1-batch", name, path)
        item = dict(source=baseline["oracle"][name], oracle=oracle, measured=measured)
        audit_profile(name, item)
        data["profiles"][name] = item
        print(name, "verified", flush=True)
    data["finishedUtc"] = datetime.now(timezone.utc).isoformat()
    (root / "results.json").write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--audit", action="store_true", help="check a saved run without regenerating")
    mode.add_argument("--scale", type=Path, help="directory generated by v1_scale.py")
    args = parser.parse_args()
    if args.audit:
        audit(json.loads((args.directory / "results.json").read_text()))
    else:
        run(args.directory.resolve(), args.scale.resolve())
    print("batch checks passed")
