"""Contract coverage is independent of the number of generated cases."""
from pathlib import Path
import tempfile
import unittest

from inputs import controls
from run import SUITES, check_apply, control_names


class ApplyMatrixTests(unittest.TestCase):
    def test_control_inventory_and_both_destinations(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work) / "inputs"
            controls(folder)
            raw = (folder / "cases.tsv").read_bytes()
            self.assertNotIn(b"\r", raw)
            self.assertEqual(38, raw.count(b"\n"))
            generated = [line.split("\t")[0] for line in
                         (folder / "cases.tsv").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(38, len(generated))
        self.assertEqual(control_names(), set(generated))
        for stems in (["mixed"], ["mixed", "runtime"]):
            names = generated.copy()
            for suite in SUITES:
                for stem in stems:
                    names += [f"{suite}/{stem}.self.csp", f"{suite}/{stem}.delta.csp"]
                names += [f"{suite}/mixed.delta.csp/{suffix}" for suffix in
                          ["wrong-base", "missing-base", "interrupt-1-True", "interrupt-5-False",
                           "interrupt-5-True"]]
            rows = [dict(name=name, exists=exists) for name in names for exists in (False, True)]
            self.assertEqual(112 if len(stems) == 2 else 104, len(rows))
            check_apply(rows, stems)
            for incorrect in (rows[1:], [rows[1], *rows[1:]], rows + rows[-1:]):
                with self.assertRaisesRegex(ValueError, "missing or duplicate"):
                    check_apply(incorrect, stems)


if __name__ == "__main__":
    unittest.main()
