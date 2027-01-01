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

    def test_shared_history_evidence(self):
        image = (DATA.parent / "REPO-GC-002-20270101-001" / "runs.json").read_bytes()
        self.assertIn(hashlib.sha256(image).hexdigest(),
                      (DATA.parents[1] / "REPO-GC-002-EVIDENCE-20270101-001.md").read_text())
        runs = json.loads(image)["runs"]
        self.assertEqual(len({run["id"] for run in runs}), 6)
        self.assertEqual(len({run["labSha256"] for run in runs}), 1)
        binaries = [run["repositorySha256"] for run in runs]
        self.assertEqual(len(set(binaries)), 3)
        self.assertEqual(binaries, binaries[::-1])
        self.assertEqual([run["variant"] for run in runs],
                         ["per ref", "frontier", "frontier + size cap",
                          "frontier + size cap", "frontier", "per ref"])
        fixtures = {}
        for run in runs:
            rows = run["results"]
            self.assertEqual([row["count"] for row in rows], [1, 8, 8, 32, 64, 256])
            for row in rows:
                self.assertEqual(row["victim"], fixtures.setdefault(row["shape"], row["victim"]))
                self.assertEqual(len(row["samples"]), 3)
                for sample in row["samples"]:
                    self.assertGreater(sample["allocated"], 0)
                    self.assertGreater(sample["ms"], 0)
        self.assertEqual(len(fixtures), 6)

    def test_exact_join_at_scale(self):
        import v1_join_scale as scale
        evidence = DATA.parents[1] / "REPO-GC-003-EVIDENCE-20270101-001.md"
        folder = DATA.parent / "REPO-GC-003-20270101-001"
        runs = set()
        cohort = None
        for parts in (1, 10, 100):
            image = (folder / f"{parts}.json").read_bytes()
            self.assertIn(hashlib.sha256(image).hexdigest(), evidence.read_text(encoding="utf-8"))
            event = json.loads(image)
            self.assertEqual((event["experiment"], event["parts"], event["dirty"], event["exit"],
                              event["verdict"]), (scale.NAME, parts, False, 0, "passed"))
            self.assertEqual(event["definition"], hashlib.sha256(
                json.dumps(event["inputs"], sort_keys=True).encode()).hexdigest())
            self.assertTrue(event["run"].startswith(scale.NAME + "/RUN-"))
            self.assertIn(event["source"][:7], event["run"])
            runs.add(event["run"])
            inputs = (event["source"], event["definition"], event["binaries"], event["controls"])
            if cohort is None:
                cohort = inputs
            self.assertEqual(inputs, cohort)
            data = event["result"]
            scale.check(data, parts)
            self.assertGreaterEqual(data["memory"]["peak"], data["memory"]["rss"])
            self.assertGreater(data["memory"]["rss"], 0)
            for phase, metric, items in (("mark", "markKeysPerSecond", "keys"),
                                         ("join", "joinRowsPerSecond", "physical")):
                self.assertAlmostEqual(data[metric], data[items] * 1000 / data[phase]["ms"])
            for name in ("kept", "replaced", "retired", "temporaryPeak", "images", "statsAllocated"):
                with self.assertRaises(ValueError):
                    scale.check({**data, name: 0}, parts)
            for name in data["estimatedBytes"]:
                with self.assertRaises(ValueError):
                    scale.check({**data, "estimatedBytes": {**data["estimatedBytes"], name: 0}}, parts)
        self.assertEqual(len(runs), 3)

        original = folder / "initial"
        self.assertEqual({p.name for p in original.glob("*.json")},
                         {"1.json", "10.json", "100-timeout.json", "100-timeout2.json"})
        for path in original.glob("*.json"):
            image = path.read_bytes()
            self.assertIn(hashlib.sha256(image).hexdigest(), evidence.read_text(encoding="utf-8"))
            event = json.loads(image)
            self.assertEqual(event["dirty"], False)
            self.assertTrue(event["source"].startswith("f4b8f63"))
            self.assertNotIn(event["run"], runs)
            runs.add(event["run"])
            if "timeout" in path.stem:
                self.assertEqual((event["parts"], event["verdict"], event["reason"]),
                                 (100, "failed", "TimeoutExpired"))
                self.assertGreaterEqual(event["wallSeconds"], event["maxWallSeconds"])
                self.assertNotIn("result", event)
            else:
                self.assertEqual((event["verdict"], event["exit"]), ("passed", 0))
                scale.check(event["result"], int(path.stem))
        self.assertEqual(len(runs), 7)
