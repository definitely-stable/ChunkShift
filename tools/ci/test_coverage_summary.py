import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).with_name("coverage_summary.py")
# Keep this expectation independent of the implementation's LANES constant.
LANES = ("net8.0", "net10.0", "net11.0", "patching-net10.0", "patching-net11.0")
REPORT = ('<coverage line-rate="0.5" branch-rate="0.25" '
          'lines-covered="2" lines-valid="4" branches-covered="1" branches-valid="4"/>')
ZERO_REPORT = ('<coverage line-rate="0" branch-rate="0" '
               'lines-covered="0" lines-valid="4" branches-covered="0" branches-valid="0"/>')


class CoverageSummaryTests(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.directory = Path(self.work.name)

    def write_report(self, lane, report=REPORT, run="run1"):
        path = self.directory / lane / run / "coverage.cobertura.xml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(report, encoding="utf-8")

    def write_all(self):
        for lane in LANES:
            self.write_report(lane)

    def run_summary(self):
        return subprocess.run([sys.executable, "-B", str(SCRIPT), str(self.directory)],
                              capture_output=True, text=True, check=False)

    def assert_rejected(self, *messages):
        result = self.run_summary()
        self.assertEqual(1, result.returncode, result.stderr)
        self.assertEqual("", result.stdout)
        for message in messages:
            self.assertIn(message, result.stderr)

    def test_exact_five_lanes_and_zero_coverage(self):
        self.write_all()
        self.write_report("net8.0", ZERO_REPORT)
        result = self.run_summary()
        self.assertEqual(0, result.returncode, result.stderr)
        rows = result.stdout.splitlines()
        self.assertEqual(["### Coverage", "", "| Test run | Lines | Branches |",
                          "|---|---|---|"], rows[:4])
        self.assertEqual(9, len(rows))
        self.assertEqual("| net8.0 | 0.0% (0/4) | 0.0% (0/0) |", rows[4])
        for lane, row in zip(LANES[1:], rows[5:]):
            self.assertEqual(f"| {lane} | 50.0% (2/4) | 25.0% (1/4) |", row)

    def test_empty_line_universe_is_not_coverage_evidence(self):
        self.write_all()
        empty = ZERO_REPORT.replace('lines-valid="4"', 'lines-valid="0"')
        self.write_report("net8.0", empty)
        self.write_report("patching-net11.0", empty)
        self.assert_rejected("net8.0: invalid report", "patching-net11.0: invalid report",
                             "no instrumented lines")

    def test_missing_one(self):
        for lane in LANES[:-1]:
            self.write_report(lane)
        self.assert_rejected("patching-net11.0: expected one report, found 0")

    def test_missing_all(self):
        self.assert_rejected(*(f"{lane}: expected one report, found 0" for lane in LANES))

    def test_duplicate(self):
        self.write_all()
        self.write_report("net8.0", run="run2")
        self.assert_rejected("net8.0: expected one report, found 2")

    def test_unexpected(self):
        self.write_all()
        self.write_report("net9.0")
        self.assert_rejected("unexpected report:", "net9.0")

    def test_wrong_set_with_exactly_five_reports(self):
        for lane in (*LANES[:-1], "net9.0"):
            self.write_report(lane)
        self.assert_rejected("unexpected report:", "net9.0", "patching-net11.0: expected one report, found 0")

    def test_report_at_root(self):
        self.write_all()
        (self.directory / "coverage.cobertura.xml").write_text(REPORT, encoding="utf-8")
        self.assert_rejected("unexpected report:")

    def test_malformed_xml(self):
        self.write_all()
        self.write_report("net11.0", "<coverage")
        self.assert_rejected("net11.0: invalid report")

    def test_invalid_report_metadata(self):
        self.write_all()
        self.write_report("net8.0", "<coverage/>")
        self.write_report("net10.0", REPORT.replace('line-rate="0.5"', 'line-rate="nan"'))
        self.assert_rejected("net8.0: invalid report", "net10.0: invalid report")


if __name__ == "__main__":
    unittest.main()
