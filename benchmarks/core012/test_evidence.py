"""Small non-timing checks for evidence seals and schedule length."""
import json
import unittest

from evidence import fingerprint, inspect
from records import analyze, schedule


class EvidenceTests(unittest.TestCase):
    def test_writer_blocks(self):
        plan = list(schedule("ABC", 10))
        self.assertEqual(len(plan), 4 * 2 * 2 * 10 * 3)
        self.assertEqual("ABCCBA" * 80, "".join(job["lane"] for job in plan))

    def test_writer_missing_or_changed_observation(self):
        run = "CORE011-CSM-004/RUN-20261230-999-aaaaaaa-linux-x64"
        spec = dict(n=10, lanes="ABC", run=run, tfm="net8.0")
        # A partial schedule must fail even when the first row is valid.
        first = next(schedule("ABC", 10))
        row = dict(Runtime=".NET 8.0.34", Architecture="X64", ProcessorCount=4,
                   ManifestId="a" * 64, FileDigest="b" * 64, RunId=run, Count=64, Sessions=8192,
                   Bidx=False, Suite="chunkshift.blake3-256.v1", Warmup=8, PairPeriod=8193,
                   AllocatedBytes=200, WallSeconds=1, CpuSeconds=1, BytesPerSession=1024, CallsPerSession=2,
                   ContentLength=4096, Idle={"Rss": 8192}, IdleMs=1000, ChunkBlockCount=1)
        with self.assertRaisesRegex(ValueError, "shorter"):
            list(analyze(spec, [(first, row)]))
        for field, value, reason in [
                ("Architecture", "Arm64", "processor settings"), ("Runtime", ".NET 10.0.8", "runtime"),
                ("FileDigest", "", "digest"), ("ManifestId", "a" * 63, "digest"),
                ("CpuSeconds", 0, "observation"), ("WallSeconds", float("nan"), "observation"),
                ("Bidx", True, "work"), ("Count", 65, "work"), ("ChunkBlockCount", 2, "block")]:
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, reason):
                list(analyze(spec, [(first, row | {field: value})]))

    def test_modified_input_or_short_samples(self):
        spec = json.dumps(dict(group="writer", commit="a", runs=["test"], tfm="net8.0",
                               started="test", count=1)).encode()
        raw = b"{}\n"
        seal = dict(count=1, spec=fingerprint(spec), sha256=fingerprint(raw), ended="test")
        data = {"spec.json": spec, "complete.json": json.dumps(seal).encode(), "summary.json": b"[]",
                "samples.jsonl": raw}
        self.assertEqual(inspect(data)["count"], 1)
        for file in ("spec.json", "samples.jsonl"):
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                inspect(data | {file: data[file] + b"\n"})
        with self.assertRaisesRegex(ValueError, "missing observations"):
            inspect(data | {"complete.json": json.dumps(seal | {"count": 2}).encode()})
