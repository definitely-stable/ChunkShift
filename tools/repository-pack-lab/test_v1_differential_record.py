"""Synthetic receipt controls. Never invoke a benchmark or the long campaign."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import v1_differential_record as record


class Serials(unittest.TestCase):
    def test_reserved_block(self):
        for first in range(1, 994):
            self.assertEqual([record.serial(str(first), str(i), "1") for i in range(7)],
                             list(range(first, first + 7)))
        for first in ("", "0", "01", "-1", "+1", "1.5", "1e2", "12\n", "994", "999", "1000"):
            with self.subTest(first=first), self.assertRaises(ValueError):
                record.serial(first, "6", "1")
        for lane, attempt in [("-1", "1"), ("7", "1"), ("6", "2"), ("0", "2"), ("5", "")]:
            with self.subTest(lane=lane, attempt=attempt), self.assertRaises(ValueError):
                record.serial("1", lane, attempt)


class Receipt(unittest.TestCase):
    def setUp(self):
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(redirect_stdout(io.StringIO()))
        source = dict(head="a"*40, dirty=False, definition_sha256="b"*64)
        self.enterContext(patch.object(record, "source", return_value=source))
        oracle = dict(python="3.14.10", zstd=[1, 5, 7])
        self.start = dict(source, **oracle, run_id="REPO-PACK-001/RUN-20270101-999-aaaaaaa-linux-x64",
                          first_serial="993", started="2027-01-01T23:59:59+00:00", dispatch="111",
                          cpu="test", os="Linux", **record.IDENTITY)
        self.enterContext(patch.object(record, "utc", return_value="2027-01-02T00:00:00+00:00"))
        (self.out / "head.txt").write_text(source["head"])
        (self.out / "status.txt").write_text("")
        (self.out / "dotnet.txt").write_text(".NET SDK\nMicrosoft.NETCore.App 10.0.16")
        vector = record.sha(record.LAB / "v1-vectors/vectors.json")
        (self.out / "vectors.log").write_text(f"Pack v1: 44 vectors, SHA-256 {vector}")
        self.windows = dict(seed=144, zstd=oracle["zstd"], levels=[1, 3, 7, 10, 19], cases=315,
                            windowLogs=[10, 11, 12, 14, 16, 17, 18, 19, 20], corpusSha256="a"*64,
                            singleSegment=dict(cases=455, corpusSha256="b"*64))
        self.diff = dict(oracle, seed=144, start=0, generated=65536, allCuts=False, crossChecked=65580,
                         checks={"ACCEPT": 2048, "REJECT": 63532}, corpusSha256="c"*64)
        for name, row in (("start.json", self.start), ("windows.json", self.windows), ("run.log", self.diff)):
            (self.out / name).write_text(json.dumps(row))
        self.receipt = self.out / "receipt.json"

    def test_complete_across_midnight_and_immutable(self):
        record.finish(self.out, "success")
        digest = record.sha(self.receipt)
        record.verify(self.out, digest)
        with self.assertRaises(FileExistsError):
            record.finish(self.out, "success")
        with self.assertRaises(ValueError):
            record.verify(self.out, "0"*64)
        for name in record.RAW:
            path = self.out / name
            data = path.read_bytes()
            path.unlink()
            with self.subTest(missing=name), self.assertRaises(ValueError):
                record.verify(self.out, digest)
            path.write_bytes(data+b" ")
            with self.subTest(changed=name), self.assertRaises(ValueError):
                record.verify(self.out, digest)
            path.write_bytes(data)
        receipt = json.loads(self.receipt.read_bytes())
        receipt["run_id"] = "wrong"
        self.receipt.write_text(json.dumps(receipt))
        with self.assertRaises(ValueError):
            record.verify(self.out, record.sha(self.receipt))

    def test_incomplete_or_failed_job_never_passes(self):
        for outcome in ("cancelled", "failure", "skipped", "success"):
            if outcome == "success":
                (self.out / "run.log").write_bytes(b"{")
            with self.subTest(outcome=outcome), self.assertRaises(ValueError):
                record.finish(self.out, outcome)
            self.assertEqual(json.loads(self.receipt.read_bytes())["status"], "failed")
            with self.assertRaises(ValueError):
                record.verify(self.out, record.sha(self.receipt))
            self.receipt.unlink()

    def test_raw_provenance(self):
        for name, replacement in (("head.txt", "a"*39+"b"), ("status.txt", " M modified"),
                                  ("dotnet.txt", ".NET SDK"), ("vectors.log", "44 vectors")):
            path = self.out / name
            data = path.read_bytes()
            path.write_text(replacement)
            with self.subTest(name=name), self.assertRaises(ValueError):
                record.finish(self.out, "success")
            self.receipt.unlink()
            path.write_bytes(data)

    def test_invalid_claims_even_before_sealing(self):
        for name, row, mutations in (
            ("start.json", self.start, dict(head="f"*40, dirty=True, definition_sha256="0"*64, first_serial="1",
                                          started="2027-01-02T00:00:01+00:00")),
            ("windows.json", self.windows, dict(seed=0, cases=314, singleSegment=dict(cases=454), zstd=[0])),
            ("run.log", self.diff, dict(seed=143, start=1, generated=64, crossChecked=0, allCuts=True,
                                       checks={"ACCEPT": 1, "REJECT": 2}, corpusSha256="bad", python="3.12.0"))):
            for key, value in mutations.items():
                with self.subTest(key=key), self.assertRaises(ValueError):
                    (self.out / name).write_text(json.dumps({**row, key: value}))
                    record.finish(self.out, "success")
                self.assertEqual(json.loads(self.receipt.read_bytes())["status"], "failed")
                self.receipt.unlink()
            (self.out / name).write_text(json.dumps(row))


if __name__ == "__main__":
    unittest.main()
