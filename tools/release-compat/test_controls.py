"""Contract coverage is independent of the number of generated cases."""
from pathlib import Path
import tempfile
import unittest

from inputs import controls, decode
from run import SUITES, check_apply, check_inventory, control_names


class ApplyMatrixTests(unittest.TestCase):
    def test_control_inventory_and_both_destinations(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work) / "inputs"
            controls(folder)
            for suite in SUITES:
                control = folder / "cuts" / suite
                content = Path(str(control) + ".bin").read_bytes()
                records = []
                csm = decode.csm.decode(Path(str(control) + ".csm").read_bytes(), records)
                self.assertEqual("valid", csm["outcome"])
                self.assertEqual(suite, csm["hashSuite"])
                self.assertEqual("fastcdc.gear.chunkshift.v1.64k", csm["profileId"])
                self.assertEqual(200, len(content))
                digest = decode.csm.HASH_SUITES[suite]
                self.assertEqual([(digest(content[:100]).digest(), 100),
                                  (digest(content[100:]).digest(), 100)], records)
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

    def test_equal_counts_cannot_hide_missing_suites_or_variants(self):
        names = ["mixed-base", "mixed-target"]
        rows = {
            "scan": [dict(suite=suite, name=name) for suite in SUITES for name in names],
            "manifest": [dict(suite=suite, file=name + suffix) for suite in SUITES
                         for name in names for suffix in (".csm", ".indexed.csm")],
            "boundary": [dict(suite=suite, IsValid=True, failure="Content") for suite in SUITES],
            "plan": [dict(suite=suite, stem="mixed") for suite in SUITES],
            "physical": [dict(suite=suite, file="mixed." + kind + ".csp")
                         for suite in SUITES for kind in ("self", "delta")],
        }
        check_inventory(rows, names, ["mixed"], "net11.0", "produce")
        for key in rows:
            duplicate = dict(rows)
            duplicate[key] = [rows[key][1], *rows[key][1:]]
            with self.assertRaisesRegex(ValueError, "missing or duplicate " + key):
                check_inventory(duplicate, names, ["mixed"], "net11.0", "produce")


if __name__ == "__main__":
    unittest.main()
