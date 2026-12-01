"""Hosted exact physical ledger and lookup replay. No timing or adoption."""
import datetime as dt
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys

from compression_a0 import LAB, ROOT, INGEST, PROJECT, DLL, prepare, digest, require
from audit_a1b import audit_real, parse_image

LANES = ("C0", "C1", "C2", "C3")
NEGATIVE = ("count-overflow", "header-index", "footer-index", "group-gap", "group-stored",
            "group-raw", "group-count", "group-encoding", "group-crc", "chunk-group", "chunk-gap",
            "chunk-length", "chunk-reserved", "hash-ordinal-outside", "hash-ordinal-duplicate",
            "hash-key-duplicate", "hash-key-unsorted", "hash-ordinal-permutation")


def strict_json(text):
    def pairs(items):
        result = {}
        for k, v in items:
            require(k not in result, "duplicate JSON key")
            result[k] = v
        return result
    def invalid(value):
        raise ValueError("nonfinite JSON value: " + value)
    return json.loads(text, object_pairs_hook=pairs, parse_constant=invalid)


def validate(rows, spec, suite, reference):
    require([r["lane"] for r in rows] == list(LANES), "lane coverage")
    base = rows[0]
    fields = ("logical_occurrences", "unique_frames", "unique_payload_bytes", "pack_count", "raw_pack_bytes")
    require([base[k] for k in fields] == reference["raw"], "A0 baseline drift")
    for row in rows:
        lane = row["lane"]
        require(row["suite"] == suite and row["verdict"] == "pass"
                and row["source_sha256"] == row["restore_sha256"] == spec["sha256"]
                and row["logical_bytes"] == spec["bytes"], "source/restore")
        require(all(type(row[k]) is int and row[k] == base[k] for k in fields), "baseline mismatch")
        packs = row["packs"]
        require([p["Pack"] for p in packs] == list(range(row["pack_count"])), "pack coverage")
        require(sum(p["Chunks"] for p in packs) == row["unique_frames"]
                and sum(p["RawPayload"] for p in packs) == row["unique_payload_bytes"]
                and sum(p["RawPhysical"] for p in packs) == row["raw_pack_bytes"], "raw pack totals")
        for p, original in zip(packs, base["packs"]):
            require(all(p[k] == original[k] for k in ("Pack", "Chunks", "RawPayload", "RawPhysical")),
                    "raw pack membership geometry")
            require(p["RawPhysical"] == p["RawPayload"] + 168 + 68 * p["Chunks"], "raw pack geometry")
            require(0 < p["CandidatePayload"] <= p["RawPayload"] and
                    0 <= p["RawGroups"] <= p["Groups"] <= p["Chunks"], "candidate bounds")
            if lane == "C0":
                require(p["CandidatePhysical"] == p["RawPhysical"] and p["CandidatePayload"] == p["RawPayload"]
                        and p["CandidateSha256"] is None, "raw reference")
                metadata = 168 + 68 * p["Chunks"]
            else:
                require(p["Groups"] > 0 and re.fullmatch(r"[0-9a-f]{64}", p["CandidateSha256"]) is not None,
                        "candidate identity")
                metadata = 168 + 68 * p["Chunks"] + 32 * p["Groups"]
            require(p["CandidateMetadata"] == metadata and p["CandidatePhysical"] == p["CandidatePayload"] + metadata,
                    "candidate exact metadata")
            choose = p["CandidatePhysical"] < p["RawPhysical"]
            require(p["Chosen"] == ("compressed-layout" if choose else "raw") and
                    p["ChosenPhysical"] == min(p["CandidatePhysical"], p["RawPhysical"]), "strict fallback")
        for key, field in (("candidate_payload_bytes", "CandidatePayload"), ("candidate_metadata_bytes", "CandidateMetadata"),
                           ("candidate_physical_bytes", "CandidatePhysical"), ("chosen_physical_bytes", "ChosenPhysical")):
            require(row[key] == sum(p[field] for p in packs), "aggregate " + key)
        require(row["chosen_compressed_packs"] == sum(p["Chosen"] == "compressed-layout" for p in packs),
                "chosen count")
        if lane != "C0":
            require([row["candidate_payload_bytes"], sum(p["Groups"] for p in packs),
                     sum(p["RawGroups"] for p in packs)] == reference[lane], "A0 group/payload drift")
        indices = row["random_indices"]
        expected_indices = sorted(range(row["logical_occurrences"]), key=lambda i: (i * 2654435761) & 0xffffffff)[:64]
        require(indices == expected_indices, "random schedule")
        for name, count, logical, sha in (("sequential", row["logical_occurrences"], spec["bytes"], spec["sha256"]),
                                         ("cold", len(indices), base["cold"]["Logical"], base["cold"]["RestoreSha256"])):
            result = row[name]
            require(result["Reads"] == count and result["Logical"] == logical and result["RestoreSha256"] == sha
                    and 0 < result["Fetched"] <= result["Decoded"] <= count * 1048576, "lookup ledger")
            if name == "cold":
                require(result["Decoded"] >= logical, "cold decoded bound")
            if lane == "C0":
                require(result["Fetched"] == result["Decoded"] == logical, "raw read ledger")


def main():
    require(os.getenv("GITHUB_ACTIONS") == "true", "hosted only")
    output = Path(sys.argv[1]).resolve()
    require(output != ROOT and ROOT not in output.parents, "output inside checkout")
    output.mkdir(parents=True, exist_ok=False)
    evidence = output / "evidence"
    evidence.mkdir()
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()
    require(not git("status", "--porcelain"), "dirty checkout")
    head = git("rev-parse", "HEAD")
    lane = sys.argv[2]
    machine = platform.machine().lower()
    require((lane == "windows-2025" and platform.system() == "Windows" and machine in ("amd64", "x86_64"))
            or (lane == "ubuntu-24.04" and platform.system() == "Linux" and machine == "x86_64")
            or (lane == "ubuntu-24.04-arm" and platform.system() == "Linux" and machine in ("aarch64", "arm64")),
            "unexpected host")
    lock_path = INGEST / "holdout-lock.json"
    baseline_path = LAB / "a1b-baseline-lock.json"
    lock = strict_json(lock_path.read_text(encoding="utf-8"))
    baseline = strict_json(baseline_path.read_text(encoding="utf-8"))
    require(set(baseline["families"]) == set(lock["corpora"]), "baseline families")
    now = dt.datetime.now(dt.timezone.utc)
    run_id = f"REPO-COMP-001/RUN-{now:%Y%m%d}-{os.environ['GITHUB_RUN_ID']}{os.environ['GITHUB_RUN_ATTEMPT']}-{head[:12]}-{lane}"
    fingerprints = [p for p in LAB.iterdir() if p.is_file()] + [lock_path, INGEST / "prepare_holdout.py",
                    ROOT / "Directory.Packages.props", ROOT / "docs/benchmarks/REPO-COMP-001-A1B-PROTOCOL.md",
                    ROOT / ".github/workflows/repository-compression-a1b.yml"]
    manifest = dict(experiment="REPO-COMP-001", phase="A1B_PHYSICAL_LOOKUP_ONLY", head=head, run_id=run_id,
                    lane=lane, host=platform.platform(), arch=machine, started_utc=now.isoformat(),
                    runtime=subprocess.check_output(["dotnet", "--info"], text=True), codec="ZstdSharp.Port 0.8.8",
                    fingerprints={p.relative_to(ROOT).as_posix(): digest(p) for p in fingerprints})
    (evidence / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    subprocess.run(["dotnet", "build", str(PROJECT), "-c", "Release"], cwd=ROOT, check=True)
    subprocess.run(["dotnet", str(DLL), "--compression-a1b-selftest", str(evidence)], cwd=ROOT, check=True)
    negatives = strict_json((evidence / "indexed-negative.json").read_text(encoding="utf-8"))
    require(len(negatives) == 36 and set(negatives) == {s + ":" + n for s in ("sha256", "blake3") for n in NEGATIVE},
            "negative coverage")
    # Retain actual synthetic images; independently parse and regenerate bytes.
    for suite in ("sha256", "blake3"):
        import io
        decoded = io.BytesIO()
        actual, _ = parse_image(evidence / (suite + "-indexed.cslab2"), suite, decoded, "C2")
        require(decoded.getvalue() == bytes([17]) * 32768 + bytes([39]) * 65536 + bytes([71]) * 262144,
                "synthetic independent restore")
    sources = output / "sources"
    prepare(sources, lock)
    (evidence / "replay.json").write_bytes((sources / "holdout-preflight.json").read_bytes())
    total = 0
    with (evidence / "samples.jsonl").open("x", encoding="utf-8") as out:
        for family, spec in lock["corpora"].items():
            path = sources / spec["file"]
            require(path.stat().st_size == spec["bytes"] and digest(path) == spec["sha256"], "source preflight")
            for suite in ("sha256", "blake3"):
                name = f"{family}-{suite}"
                private = output / "private" / name
                command = ["dotnet", str(DLL), "--compression-a1b", suite, str(path), spec["sha256"], str(private)]
                child = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=900)
                (evidence / (name + ".stdout")).write_text(child.stdout, encoding="utf-8")
                (evidence / (name + ".stderr")).write_text(child.stderr, encoding="utf-8")
                require(child.returncode == 0, f"{name}: child failed")
                rows = [strict_json(line) for line in child.stdout.splitlines()]
                validate(rows, spec, suite, baseline["families"][family])
                roots = list(private.iterdir())
                require(len(roots) == 1 and roots[0].is_dir(), "sample root")
                occurrences_path = roots[0] / "occurrences.json"
                occurrences = strict_json(occurrences_path.read_text(encoding="utf-8"))
                audited = audit_real(roots[0], rows, occurrences, spec, suite)
                (evidence / (name + ".audit.json")).write_text(json.dumps(dict(
                    family=family, suite=suite, occurrence_sha256=digest(occurrences_path), rows=audited), indent=2),
                    encoding="utf-8")
                shutil.rmtree(private)
                for row in rows:
                    out.write(json.dumps(dict(row, family=family, run_id=run_id, command=command)) + "\n")
                    total += 1
            require(digest(path) == spec["sha256"], "source postflight")
    require(total == 32, "incomplete replay")
    (evidence / "complete.json").write_text(json.dumps(dict(run_id=run_id, rows=total,
        samples_sha256=digest(evidence / "samples.jsonl"), verdict="PHYSICAL_LOOKUP_ONLY")), encoding="utf-8")
    print("32/32 exact physical rows; 24 independently restored candidate lanes; 36/36 indexed negative cases; no timing claim")


if __name__ == "__main__":
    main()
