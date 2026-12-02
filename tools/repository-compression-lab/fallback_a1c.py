"""A1c.1: forced whole-pack fallback through the unchanged A1b pipeline."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile

from compression_a1b import ROOT, DLL, LANES, strict_json, validate
from audit_a1b import audit_real, require

SIZE = 4 * 1048576
LOCK = {
    "incompressible": "135c4b5f51d8c6f37bacfa1a6586f58046915a9b6ebac5e9f2b1ee9c7fc7e76e",
    "compressible": "358af9a849b47a9b3e802f4659fb48ce15fa948cc7ac023303dfc4e150fd9138",
}
FIELDS = ("logical_occurrences", "unique_frames", "unique_payload_bytes", "pack_count", "raw_pack_bytes")


def fixture(kind, path):
    with path.open("xb") as out:
        if kind == "incompressible":
            for i in range(SIZE // 32):
                out.write(hashlib.sha256(struct.pack("<Q", i)).digest())
        else:
            for i in range(32):
                out.write(bytes([i + 1]) * 131072)
    require(path.stat().st_size == SIZE and hashlib.sha256(path.read_bytes()).hexdigest() == LOCK[kind],
            "fixed fixture digest")


def check(rows, spec, suite, kind):
    require([r["lane"] for r in rows] == list(LANES), "fixture lane coverage")
    base = rows[0]
    # No A0 reference exists for these new fixtures. Reuse its structural
    # validator with explicitly observed geometry, NOT as independent evidence.
    ref = {"raw": [base[k] for k in FIELDS]}
    for row in rows[1:]:
        ref[row["lane"]] = [row["candidate_payload_bytes"], sum(p["Groups"] for p in row["packs"]),
                            sum(p["RawGroups"] for p in row["packs"])]
    validate(rows, spec, suite, ref)
    require(base["pack_count"] == 1 and base["unique_frames"] > 1, "one multi-chunk fixture pack")
    for row in rows[1:]:
        p = row["packs"][0]
        if kind == "incompressible":
            require(p["CandidatePayload"] == p["RawPayload"] and p["RawGroups"] == p["Groups"],
                    "expected incompressible payload")
            require(p["CandidatePhysical"] - p["RawPhysical"] == 32 * p["Groups"] > 0,
                    "actual metadata expansion")
            require(p["Chosen"] == "raw" and p["ChosenPhysical"] == p["RawPhysical"]
                    and row["chosen_compressed_packs"] == 0, "mandatory raw fallback")
            require(row["sequential"] == base["sequential"] and row["cold"] == base["cold"],
                    "actual raw restore/lookup path")
        else:
            require(p["CandidatePayload"] < p["RawPayload"] and p["RawGroups"] < p["Groups"]
                    and p["CandidatePhysical"] < p["RawPhysical"] and p["Chosen"] == "compressed-layout"
                    and p["ChosenPhysical"] == p["CandidatePhysical"] and row["chosen_compressed_packs"] == 1,
                    "positive compression control")


def main():
    require(os.getenv("GITHUB_ACTIONS") == "true", "hosted only")
    output = Path(sys.argv[1]).resolve()
    require(output != ROOT and ROOT not in output.parents and output.is_dir(), "evidence directory")
    evidence = output / "fallback"
    evidence.mkdir()
    reports = []
    with tempfile.TemporaryDirectory(prefix="comp-a1c-fallback-", dir=output.parent) as temp:
        private = Path(temp)
        for kind in LOCK:
            source = private / (kind + ".bin")
            fixture(kind, source)
            spec = dict(bytes=SIZE, sha256=LOCK[kind])
            for suite in ("sha256", "blake3"):
                name = kind + "-" + suite
                sample = private / name
                child = subprocess.run(["dotnet", str(DLL), "--compression-a1b", suite, str(source),
                                        spec["sha256"], str(sample)], cwd=ROOT, capture_output=True,
                                       text=True, timeout=300)
                (evidence / (name + ".stdout")).write_text(child.stdout, encoding="utf-8")
                (evidence / (name + ".stderr")).write_text(child.stderr, encoding="utf-8")
                require(child.returncode == 0 and not child.stderr.strip(), "fixture child: " + name)
                rows = [strict_json(line) for line in child.stdout.splitlines()]
                check(rows, spec, suite, kind)
                roots = list(sample.iterdir())
                require(len(roots) == 1 and roots[0].is_dir(), "sample root")
                root = roots[0]
                occurrence_bytes = (root / "occurrences.json").read_bytes()
                occurrences = strict_json(occurrence_bytes.decode("utf-8"))
                audited = audit_real(root, rows, occurrences, spec, suite)
                # Synthetic only; retain actual candidate images and occurrence
                # inventory so a later off-runner audit can repeat restoration.
                retained = evidence / name
                retained.mkdir()
                (retained / "occurrences.json").write_bytes(occurrence_bytes)
                for image in sorted(root.glob("*.cslab2")):
                    shutil.copyfile(image, retained / image.name)
                reports.append(dict(kind=kind, suite=suite, fixture_sha256=LOCK[kind],
                                    occurrence_sha256=hashlib.sha256(occurrence_bytes).hexdigest(),
                                    rows=rows, independent=audited))
                shutil.rmtree(sample)
    require(len(reports) == 4 and sum(len(r["rows"]) for r in reports) == 16, "complete fixture matrix")
    (evidence / "complete.json").write_text(json.dumps(dict(phase="A1C1_FALLBACK_WITNESS",
        fixtures=LOCK, reports=reports, rows=16, candidate_images=12, raw_fallback_cases=6,
        positive_cases=6), indent=2), encoding="utf-8")
    print("16/16 fixture rows; 6/6 real raw fallback and 6/6 positive selection; 12 independent restores")


if __name__ == "__main__":
    main()
