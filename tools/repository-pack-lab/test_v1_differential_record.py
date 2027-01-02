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

    def test_partial_rerun_still_needs_a_full_fresh_block(self):
        for attempt in range(1, 143):
            last = 993 - 7 * (attempt - 1)
            self.assertEqual([record.serial(str(last), str(i), str(attempt)) for i in range(7)],
                             list(range(993, 1000)))
            with self.assertRaises(ValueError):
                record.serial(str(last + 1), "0", str(attempt))
        self.assertEqual(record.serial("1", "5", "2"), 13)
        self.assertEqual(record.serial("1", "0", "142"), 988)
        with self.assertRaises(ValueError):
            record.serial("1", "0", "143")

    def test_canonical_decimal_only(self):
        for value in ("", "0", "01", "-1", "+1", "1.5", "1e2", "12\n", " 1", "١", "994", "999", "1000", 1, True):
            with self.subTest(first=value), self.assertRaises(ValueError):
                record.serial(value, "6", "1")
            with self.subTest(attempt=value), self.assertRaises(ValueError):
                record.serial("1", "0", value)
        for lane in ("-1", "7", "06", "1.0", " 2", "0\n"):
            with self.subTest(lane=lane), self.assertRaises(ValueError):
                record.serial("1", lane, "1")


class Receipt(unittest.TestCase):
    def setUp(self):
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(redirect_stdout(io.StringIO()))
        source = dict(head="a"*40, dirty=False, definition_sha256="b"*64)
        self.enterContext(patch.object(record, "source", return_value=source))
        oracle = dict(python="3.14.10", zstd=[1, 5, 7])
        self.start = dict(source, **oracle, run_id="REPO-PACK-001/RUN-20270101-999-aaaaaaa-linux-x64",
                          first_serial="986", attempt="2", started="2027-01-01T23:59:59+00:00", dispatch="111",
                          cpu="test", os="Linux", **record.IDENTITY)
        self.enterContext(patch.object(record, "utc", return_value="2027-01-02T00:00:00+00:00"))
        (self.out / "head.txt").write_text(source["head"])
        (self.out / "status.txt").write_text("")
        (self.out / "dotnet.txt").write_text(
            ".NET SDK:\n Version:           11.0.101\n\n.NET runtimes installed:\n"
            "  Microsoft.AspNetCore.App 10.0.16 [/usr/share/dotnet/shared/Microsoft.AspNetCore.App]\n"
            "  Microsoft.NETCore.App 10.0.16 [/usr/share/dotnet/shared/Microsoft.NETCore.App]\n"
            "  Microsoft.NETCore.App 11.0.1 [/usr/share/dotnet/shared/Microsoft.NETCore.App]\n")
        vector = record.sha(record.LAB / "v1-vectors/vectors.json")
        (self.out / "vectors.log").write_text(f"Pack v1: 44 vectors, SHA-256 {vector}")
        self.windows = dict(seed=144, zstd=oracle["zstd"], levels=[1, 3, 7, 10, 19], cases=315,
                            windowLogs=[10, 11, 12, 14, 16, 17, 18, 19, 20], corpusSha256="a"*64,
                            singleSegment=dict(cases=455, corpusSha256="b"*64))
        self.diff = dict(oracle, seed=144, start=0, generated=65536, allCuts=False, crossChecked=65580,
                         checks={"ACCEPT": 12_000, "REJECT": 53_580}, corpusSha256="c"*64)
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
        self.assertEqual(receipt["attempt"], "2")
        self.assertEqual(receipt["sdk"], "11.0.101")
        self.assertEqual(receipt["installed_runtimes"], ["10.0.16"])
        for key, value in [("run_id", "wrong"), ("attempt", "1"), ("installed_runtimes", ["11.0.1"])]:
            self.receipt.write_text(json.dumps({**receipt, key: value}))
            with self.subTest(key=key), self.assertRaises(ValueError):
                record.verify(self.out, record.sha(self.receipt))

    def test_attempt_cannot_be_relabelled_in_replay(self):
        record.finish(self.out, "success")
        receipt = json.loads(self.receipt.read_bytes())
        for attempt in ("1", "02", "3", 2):
            (self.out / "start.json").write_text(json.dumps({**self.start, "attempt": attempt}))
            receipt.update(attempt=attempt, raw_sha256=record.files(self.out))
            self.receipt.write_text(json.dumps(receipt))
            with self.subTest(attempt=attempt), self.assertRaises(ValueError):
                record.verify(self.out, record.sha(self.receipt))

    def test_runtime_identity(self):
        path = self.out / "dotnet.txt"
        info = path.read_text()
        for old, new in (("11.0.101", "10.0.405"), ("10.0.16", "10.1.0"), ("10.0.16", "10.0.16rc1"),
                         ("Microsoft.NETCore.App 10", "Microsoft.AspNetCore.App 10")):
            path.write_text(info.replace(old, new))
            with self.subTest(replacement=new), self.assertRaises(ValueError):
                record.finish(self.out, "success")
            self.receipt.unlink()

    def test_verdict_bounds_from_the_mutation_schedule(self):
        import v1_differential as oracle

        # Inspect a single mutation cycle. Only three mutation categories
        # can yield either outcome, regardless of the runtime's zstd version.
        cycle = [oracle.generated(144, i)[2] for i in range(len(oracle.MUTATIONS))]
        self.assertEqual(cycle, ["ACCEPT"] * 7 + ["REJECT"] * 31 + [None] * 3)
        golden = [row["fullVerify"] for row in oracle.load_examples(oracle.VECTORS)]
        n, tail = divmod(self.diff["generated"], len(cycle))

        def minimum(verdict):
            return golden.count(verdict) + n * cycle.count(verdict) + cycle[:tail].count(verdict)

        low, high = minimum("ACCEPT"), self.diff["crossChecked"] - minimum("REJECT")
        self.assertEqual((low, high), (11_204, 15_998))
        for accepted in (2048, low - 1, low, high, high + 1):
            values = {"ACCEPT": accepted, "REJECT": self.diff["crossChecked"] - accepted}
            (self.out / "run.log").write_text(json.dumps({**self.diff, "checks": values}))
            with self.subTest(accepted=accepted):
                if low <= accepted <= high:
                    record.finish(self.out, "success")
                    record.verify(self.out, record.sha(self.receipt))
                else:
                    with self.assertRaisesRegex(ValueError, "Differential coverage"):
                        record.finish(self.out, "success")
                    self.assertEqual(json.loads(self.receipt.read_bytes())["status"], "failed")
            self.receipt.unlink()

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
            ("start.json", self.start, dict(head="f"*40, dirty=True, definition_sha256="0"*64, first_serial="1", attempt="1",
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
