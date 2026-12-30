"""Hosted A0 calibration. No performance or format-adoption verdict."""
import datetime as dt
import json
import os
from pathlib import Path
import platform
import subprocess
import sys

LAB = Path(__file__).resolve().parent
ROOT = LAB.parents[1]
INGEST = LAB.parent / "repository-ingest-lab"
# Reuse only the accepted, unchanged acquisition helper and source lock.
sys.path.insert(0, str(INGEST))
from prepare_holdout import prepare, digest, require

PROJECT = LAB / "ChunkShift.Repository.CompressionLab.csproj"
DLL = LAB / "bin/Release/net10.0/ChunkShift.Repository.CompressionLab.dll"


def build_lab() -> str:
    """Build the measured executable and identify its resolved codec."""
    subprocess.run(["dotnet", "build", str(PROJECT), "-c", "Release"], cwd=ROOT, check=True)
    libraries = json.loads(DLL.with_suffix(".deps.json").read_text(encoding="utf-8"))["libraries"]
    codecs = [key for key in libraries if key.startswith("ZstdSharp.Port/")]
    require(len(codecs) == 1, "expected one resolved ZstdSharp.Port dependency")
    return codecs[0].replace("/", " ")


def validate(rows, spec, suite):
    require([r["lane"] for r in rows] == ["C0", "C1", "C2", "C3"], "lane coverage")
    base = rows[0]
    for row in rows:
        require(row["verdict"] == "pass" and row["suite"] == suite
                and row["source_sha256"] == row["restore_sha256"] == spec["sha256"]
                and row["logical_bytes"] == spec["bytes"], "identity or restore failure")
        for field in ("logical_bytes", "logical_occurrences", "unique_frames",
                      "unique_payload_bytes", "pack_count", "raw_pack_bytes"):
            require(type(row[field]) is int and row[field] > 0 and row[field] == base[field], field)
        metadata = 168 * row["pack_count"] + 68 * row["unique_frames"]
        require(base["raw_pack_bytes"] == base["unique_payload_bytes"] + metadata
                and row["modeled_total_bytes"] == row["actual_payload_bytes"] + row["modeled_metadata_bytes"],
                "physical ledger mismatch")
        if row["lane"] == "C0":
            require(row["actual_payload_bytes"] == row["unique_payload_bytes"]
                    and row["modeled_metadata_bytes"] == metadata, "raw ledger")
            continue
        groups = row["groups"]
        bound = 1048576 if row["lane"] == "C3" else 262144
        require(row["group_bound"] == bound and len(groups) == row["group_count"] > 0, "group coverage")
        offset = raw = chunks = fallback = 0
        for g in groups:
            require(type(g["compressed"]) is bool and g["offset"] == offset
                    and 0 < g["stored"] <= g["raw"] <= bound and g["chunks"] > 0
                    and (g["stored"] < g["raw"]) == g["compressed"], "group geometry")
            require(row["lane"] != "C1" or g["chunks"] == 1, "single-chunk lane")
            offset += g["stored"]
            raw += g["raw"]
            chunks += g["chunks"]
            fallback += not g["compressed"]
        require((offset, raw, chunks, fallback) == (row["actual_payload_bytes"], row["unique_payload_bytes"],
                row["unique_frames"], row["raw_groups"]), "group ledger")
        require(row["modeled_metadata_bytes"] == metadata + 24 * len(groups), "metadata model")
        require(0 < row["sequential_fetched_bytes"] <= row["cold_fetched_bytes"]
                and row["logical_bytes"] <= row["cold_decoded_bytes"]
                and row["sequential_decoded_bytes"] <= row["cold_decoded_bytes"], "read model")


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
    commit = git("rev-parse", "HEAD")
    lock_path = INGEST / "holdout-lock.json"
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    lane = sys.argv[2]
    arch = platform.machine().lower()
    require((lane == "windows-2025" and platform.system() == "Windows" and arch in ("amd64", "x86_64"))
            or (lane == "ubuntu-24.04" and platform.system() == "Linux" and arch == "x86_64")
            or (lane == "ubuntu-24.04-arm" and platform.system() == "Linux" and arch in ("aarch64", "arm64")),
            "unexpected runner")
    now = dt.datetime.now(dt.timezone.utc)
    run_id = f"REPO-COMP-001/RUN-{now:%Y%m%d}-{os.environ['GITHUB_RUN_ID']}{os.environ['GITHUB_RUN_ATTEMPT']}-{commit[:12]}-{lane}"
    fingerprint_paths = [Path(__file__), LAB / "CompressionA0.cs", PROJECT, lock_path,
                         INGEST / "prepare_holdout.py", LAB / "Program.cs", LAB / "test_compression_a0.py",
                         ROOT / "src/ChunkShift.Repository/ChunkShift.Repository.csproj", ROOT / "Directory.Packages.props", ROOT / "docs/benchmarks/REPO-COMP-001-A0-PROTOCOL.md",
                         ROOT / ".github/workflows/repository-compression-a0.yml"]
    codec = build_lab()
    manifest = dict(experiment="REPO-COMP-001", phase="A0_CALIBRATION_ONLY", issues=[138, 144, 146],
                    run_id=run_id, commit=commit, dirty=False, started_utc=now.isoformat(),
                    runner=lane, image=os.getenv("ImageVersion"), host=platform.platform(), arch=arch,
                    runtime=subprocess.check_output(["dotnet", "--info"], text=True), codec=codec,
                    fingerprints={p.relative_to(ROOT).as_posix(): digest(p) for p in fingerprint_paths},
                    sample_count=8, isolation="one fresh JIT process per family/suite; fixed lanes, no timing")
    (evidence / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    sources = output / "sources"
    prepare(sources, lock)
    (evidence / "replay.json").write_bytes((sources / "holdout-preflight.json").read_bytes())
    total = 0
    with (evidence / "samples.jsonl").open("x", encoding="utf-8") as out:
        for family, spec in lock["corpora"].items():
            path = sources / spec["file"]
            require(path.stat().st_size == spec["bytes"] and digest(path) == spec["sha256"], "source preflight")
            for suite in ("sha256", "blake3"):
                command = ["dotnet", str(DLL), "--compression-a0", suite, str(path), spec["sha256"], str(output / "private")]
                child = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=600)
                name = f"{family}-{suite}"
                (evidence / (name + ".stdout")).write_text(child.stdout, encoding="utf-8")
                (evidence / (name + ".stderr")).write_text(child.stderr, encoding="utf-8")
                require(child.returncode == 0, f"{name}: child failed")
                rows = [json.loads(line) for line in child.stdout.splitlines()]
                validate(rows, spec, suite)
                for row in rows:
                    out.write(json.dumps(dict(row, family=family, run_id=run_id, command=command)) + "\n")
                    total += 1
            require(digest(path) == spec["sha256"], "source postflight")
    require(total == 32, "incomplete calibration")
    (evidence / "complete.json").write_text(json.dumps(dict(run_id=run_id, rows=total,
        samples_sha256=digest(evidence / "samples.jsonl"), verdict="CALIBRATION_ONLY")), encoding="utf-8")
    print("32/32 lane rows verified; CALIBRATION_ONLY")


if __name__ == "__main__":
    main()
