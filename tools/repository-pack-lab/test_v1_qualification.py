"""Small offline checks for the retained generation and multilayer studies."""

from contextlib import redirect_stdout
from copy import deepcopy
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import struct
import unittest

from v1_billion import expected_outputs
from v1_multilayer import audit
from v1_segment_oracle import Limits, read_catalog
from v1_segments import PART, token

DATA = Path(__file__).resolve().parents[2] / "docs/research/results/data"


class QualificationTests(unittest.TestCase):
    def test_billion_catalog_and_prior_prefixes(self):
        path = DATA / "REPO-INDEX-007-20270101-001"
        row = json.loads((path / "results.json").read_bytes())["runs"][1]
        data = row["result"]
        image = (path / "catalog.gic").read_bytes()
        pin = bytes.fromhex(row["audit"]["catalog"])
        self.assertEqual(len(image), 224096)
        self.assertEqual(pin.hex(), data["catalog"])
        parent, entries = read_catalog(image, pin, Limits(total_rows=10**9, total_bytes=62019416096))
        self.assertIsNone(parent)
        self.assertEqual(len(entries), 2000)
        for i, entry in enumerate(entries):
            self.assertEqual((entry.level, entry.suite, entry.keys, entry.copies, entry.packs),
                             (1, 2, PART, 0, 125))
            self.assertEqual((entry.first, entry.last), (token(i * PART), token((i + 1) * PART - 1)))
        self.assertEqual(sum(entry.size for entry in entries), 62019192000)
        for key in ("bytesOpened", "parsedBytes", "imageBytes", "generatedBytes"):
            self.assertEqual(data[key], 62019192000)
        self.assertEqual(data["packTableBytes"], 19000000)
        self.assertEqual(data["segmentsOpened"], 2000)
        self.assertEqual((data["queries"], data["hits"], data["misses"]), (16000, 10000, 6000))
        self.assertEqual(expected_outputs(2000), data["outputSha256"])
        prior = json.loads((DATA / "REPO-INDEX-006-20261231-001/results.json").read_bytes())
        samples = prior["workers"]["scale"]["result"]["samples"]
        for n, sample in zip((2, 20, 200), samples, strict=True):
            prefix = bytearray(image[:64 + 112 * n])
            struct.pack_into("<I", prefix, 16, n)
            self.assertEqual(sha256(prefix).hexdigest(), sample["inventory"]["catalog"])
            self.assertEqual(row["catalogPrefixes"][str(n)], sample["inventory"]["catalog"])

    def test_lifecycle_repetition_is_not_distinct_coverage(self):
        data = json.loads((DATA / "REPO-PUBLISH-004-20270101-001/results.json").read_bytes())
        self.assertEqual([run["role"] for run in data["runs"]],
                         ["pilot", "ten", "hundred", "ten-windows", "unique-million"])
        for run in data["runs"]:
            if run["role"] == "hundred":
                self.assertEqual(run["failure"]["code"], 124)
                self.assertNotIn("result", run)
                continue
            result, oracle = run["result"], run["oracleResult"]
            n, q = run["unique"], run["logicalLookups"]
            self.assertEqual(result["unique"] * result["repeats"], q)
            self.assertEqual((oracle["verifiedLocations"], oracle["verifiedOccurrences"]), (n, q))
            self.assertEqual(result["restoredBytes"], 8 * q)
            self.assertEqual(result["packBytes"], 68 * n + 168 * result["packCount"])
            self.assertEqual(result["sha256"], oracle["sha256"])
            self.assertEqual([p["sequence"] for p in result["phases"]], [None, 1, 2, 2, 3, 4, 4, 4, 4])
            for phase in result["phases"][2:]:
                self.assertEqual((phase["root"], phase["locations"]), (oracle["root"], n))

    def test_multilayer_counts_and_negative_controls(self):
        path = DATA / "REPO-LOC-002-20270101-001"
        files = sorted(path.glob("*.json"))
        self.assertEqual({f.stem for f in files}, {"initial", "groups", "quiet", "suffix", "suffix-quiet", "bounded"})
        pairs = json.loads((path / "interleaved/sparse.json").read_bytes())
        row = pairs["rows"][0]
        self.assertEqual((row["profile"], row["length"], row["expected"], row["oracle"]),
                         ("sparse", 64, 58, 3219848))
        self.assertEqual(len(pairs["pairs"]), 26)
        for i, pair in enumerate(pairs["pairs"]):
            self.assertEqual(list(pair), ["candidate", "base"] if i % 2 else ["base", "candidate"])
            self.assertTrue(all(cost["Ms"] > 0 and cost["CpuMs"] > 0 for cost in pair.values()))
        with redirect_stdout(StringIO()):
            for file in files:
                data = json.loads(file.read_bytes())
                audit(data)
            for column in ("oracle", "expected", "residentImageBytes", "segmentsOpened"):
                bad = deepcopy(data)
                bad["runs"][0]["rows"][0][column] += 1
                with self.assertRaises(ValueError):
                    audit(bad)
            data["runs"].reverse()
            data["runs"][0]["lane"] = "candidate"
            with self.assertRaises(ValueError):
                audit(data)
