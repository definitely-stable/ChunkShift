"""Offline geometry and accounting checks. No timing threshold on a shared host."""
import hashlib
import json
from pathlib import Path
import unittest

DATA = Path(__file__).resolve().parents[2] / "docs/research/results/data/REPO-GC-001-20270101-001"


class CollectionEvidenceTests(unittest.TestCase):
    def test_external_mark_carries(self):
        image = (DATA / "results.json").read_bytes()
        record = json.loads(image)
        self.assertIn(hashlib.sha256(image).hexdigest(),
                      (DATA.parents[1] / "REPO-GC-001-EVIDENCE-20270101-001.md").read_text())
        self.assertEqual(len(record["runs"]), 3)
        for groups, run in zip((1, 10, 100), record["runs"], strict=True):
            self.assertEqual(run["status"], 0)
            result = run["result"]
            self.assertEqual(result["runKeys"], 1_000_000)
            count = groups * result["runKeys"]
            self.assertEqual((result["count"], result["verified"]), (count, count))
            self.assertLessEqual(result["peakRss"], 256 << 20)
            # All groups on these rows are full, including the last spill.
            # The remainder at every nonterminal level also needs a merge.
            written = 0
            passes = 0
            while True:
                written += 34 * count
                passes += 1
                if groups == 1:
                    break
                groups = (groups + 15) // 16
            self.assertEqual((result["passes"], result["bytesWritten"]), (passes, written))
            self.assertEqual(result["finalBytes"], 34 * count)
            self.assertEqual(result["peakTempBytes"], min(written, 68 * count))

    def test_partial_pack_accounting(self):
        result = json.loads((DATA / "cost.json").read_bytes())
        self.assertEqual((result["copiedFrames"], result["deleted"]), (256, 1))
        self.assertEqual(len(result["joins"]), 5)
        self.assertEqual([x["transfer"] for x in result["samples"]], [True, False, False, True])
        # Each half contains the same number of raw and compressed rows.
        # Whole packs have two such halves, with one shared header and tail.
        self.assertEqual(len({x["physicalBytes"] for x in result["samples"]}), 1)
        half = result["samples"][0]["physicalBytes"]
        self.assertEqual(result["newBytes"] - half, result["oldBytes"] // 2)
        self.assertGreater(result["oldBytes"], result["newBytes"])
        self.assertEqual(result["oldBytes"] % 2, 0)
