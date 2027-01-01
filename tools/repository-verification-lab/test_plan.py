"""Replay the accepted HTTP comparison and reject damaged observations."""
from hashlib import sha256
import gzip
import json
from pathlib import Path
import unittest

import audit_plan as plan

RESULTS = Path(__file__).resolve().parents[2] / "docs/research/results"
SAMPLES = RESULTS / "data/REPO-REMOTE-004-20270101-001"
REPORT = RESULTS / "REPO-REMOTE-004-EVIDENCE-20270101-001.md"


class ReconstructionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.compressed = (SAMPLES / "raw.tsv.gz").read_bytes()
        cls.raw = gzip.decompress(cls.compressed)

    def test_retained_attempts(self):
        manifest = (SAMPLES / "runs.json").read_bytes()
        report = REPORT.read_text(encoding="utf-8")
        for data in (manifest, self.raw, self.compressed):
            self.assertIn(sha256(data).hexdigest(), report)
        records = json.loads(manifest)
        self.assertEqual(["not-started", "rejected", "passed", "passed"], [r["verdict"] for r in records])
        self.assertEqual(len({r["run"] for r in records}), len(records))
        for record in records:
            self.assertIn(record["run"], report)
            self.assertIn(record["source"][:7], record["run"])
        self.assertIn("Unresolved manifest key or length", records[1]["reason"])
        success = records[2]
        self.assertEqual(0, success["exit"])
        self.assertEqual(sha256(self.raw).hexdigest(), success["sha256"])
        self.assertEqual(sha256(self.compressed).hexdigest(), success["compressedSha256"])
        results, lookups = plan.audit(self.raw.decode())
        self.assertEqual((44, 16), (len(results), len(lookups)))

    def test_confirmation_retains_every_structural_result(self):
        record = json.loads((SAMPLES / "runs.json").read_bytes())[3]
        report = REPORT.read_text(encoding="utf-8")
        self.assertEqual(0, record["exit"])
        self.assertEqual("raw-004.tsv.gz", record["result"])
        archive = (SAMPLES / record["result"]).read_bytes()
        raw = gzip.decompress(archive)
        for data, key in [(raw, "sha256"), (archive, "compressedSha256")]:
            self.assertEqual(record[key], sha256(data).hexdigest())
            self.assertIn(record[key], report)
        a, b = [plan.audit(x.decode()) for x in (self.raw, raw)]
        for before, after in zip(a[0], b[0], strict=True):
            for key, value in before.items():
                if key not in {"first", "total", "cpu", "allocated"}:
                    self.assertEqual(value, after[key], key)
        for before, after in zip(a[1], b[1], strict=True):
            self.assertEqual(before[:-1], after[:-1])

    def test_rejects_bad_observations(self):
        lines = self.raw.decode().splitlines()
        idx = next(i for i, line in enumerate(lines) if line.startswith("restore\t0\tbatch\t0\t"))
        for key in ("seed", "cache", "bytes", "candidates", "selected", "ranges", "packs", "gets",
                    "reorder", "verified", "payload", "entity", "opened", "retries", "digest", "trace"):
            with self.subTest(key=key):
                fields = lines[idx].split("\t")
                if key == "digest":
                    fields[-2] = "0" * 64
                elif key == "trace":
                    fields[-1] = fields[-1].replace("Success", "Transient", 1)
                else:
                    position = 4 + plan.METRICS.index(key)
                    fields[position] = str(int(fields[position]) + 1)
                with self.assertRaises(ValueError):
                    plan.audit("\n".join(lines[:idx] + ["\t".join(fields)] + lines[idx+1:]))
        with self.assertRaises(ValueError):
            plan.audit(self.raw.decode() + "unpaired result\n")
