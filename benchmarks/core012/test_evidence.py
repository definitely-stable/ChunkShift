"""Small non-timing checks for evidence seals and schedule length."""
import json
import unittest

from evidence import fingerprint, inspect
from records import schedule


class EvidenceTests(unittest.TestCase):
    def test_writer_blocks(self):
        plan = list(schedule("ABC", 10))
        self.assertEqual(len(plan), 4 * 2 * 2 * 10 * 3)
        self.assertEqual("ABCCBA" * 80, "".join(job["lane"] for job in plan))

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
