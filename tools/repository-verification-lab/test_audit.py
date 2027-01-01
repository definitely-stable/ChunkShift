"""Negative controls for the retained REPO-VERIFY-002 results."""

import csv
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import unittest

import audit

DATA = Path(__file__).resolve().parents[2] / "docs/research/results/data/REPO-VERIFY-002-20270101-001"


def change_measurement(data, run, case):
    with data.open(newline="") as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    selected = next(row for row in rows if row["phase"] == "mixed" and row["lane"] == "C")
    if case == "wrong-hit":
        selected["hits"] = str(int(selected["hits"]) + 1)
    elif case == "wrong-charge":
        selected["retained_bytes"] = str(int(selected["retained_bytes"]) - 1)
    elif case == "duplicate-row":
        rows.append(dict(selected))
    elif case == "missing-sample":
        rows.remove(selected)
    elif case == "bad-order":
        selected["position"] = str(1 + int(selected["position"]) % 3)
    else:
        raise AssertionError(case)
    with data.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, delimiter="\t", fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    # Force the semantic checks to catch the altered sample.
    run["raw_sha256"] = hashlib.sha256(data.read_bytes()).hexdigest()


class EvidenceTests(unittest.TestCase):
    def test_bad_evidence_is_rejected(self):
        for series in ("original", "reused"):
            audit.load(DATA / series)
            for case in ("payload", "wrong-hit", "wrong-charge", "duplicate-row", "missing-sample",
                         "bad-order", "wrong-id", "missing-run"):
                with self.subTest(series=series, case=case), tempfile.TemporaryDirectory() as temp:
                    directory = Path(temp) / "copy"
                    shutil.copytree(DATA / series, directory)
                    path = directory / "manifest.json"
                    manifest = json.loads(path.read_text())
                    run = next(r for r in manifest["runs"] if r["mode"] == "zstd")
                    data = directory / run["raw"]
                    if case == "wrong-id":
                        run["id"] = manifest["runs"][0]["id"]
                    elif case == "missing-run":
                        manifest["runs"].pop()
                    elif case == "payload":
                        data.write_bytes(data.read_bytes() + b" ")
                    else:
                        change_measurement(data, run, case)
                    path.write_text(json.dumps(manifest))
                    with self.assertRaisesRegex(ValueError, "Evidence mismatch"):
                        audit.load(directory)


if __name__ == "__main__":
    unittest.main()
