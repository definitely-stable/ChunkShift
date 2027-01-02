"""Offline controls. No signing material, service process or provider dependency."""
from copy import deepcopy
from io import StringIO
import json
from types import SimpleNamespace
import unittest

import capture
import scope


def lane():
    rows = {}
    def row(name, *values):
        scope.parse(rows, [name, *map(str, values)])
    row("runtime", 10, 0, 16)
    row("fixture", 524365, 6, 524893, 151071, 646, 426, 0)
    row("publish1", 12, 12, 2, 1, 0, 12, 528657, 10)
    row("replay1", 12, 0, 2, 0, 0, 0, 528657, 10)
    row("advance2", 12, 12, 2, 0, 1, 8, 528657, 10)
    row("full", 0, 11, 2, 4020, 10)
    row("cold", 0, 5, 2, 2424, 10)
    row("current", 0, 5, 2, 2424, 10)
    row("warm", 5, 0, 2, 256, 10)
    row("guards", 4, 0, 0)
    row("scope", 3, 0, 0)
    row("wrongVersion", 1, 412, 0, 10)
    row("moved", 5, 2, 10)
    row("stale", 0, 1, 10)
    for name in scope.OUTPUTS:
        row(name, 13, 257, 1, 1, 151071, 0, 10)
    return dict(rows=rows, grants=deepcopy(scope.BUDGETS))


class Controls(unittest.TestCase):
    def test_runtime_binding(self):
        scope.current_provider(scope.PROVIDERS, {"ws": "8.23.4"})
        for digest, env in ((scope.ORIGINAL_PROVIDERS, {}), (scope.ORIGINAL_PROVIDERS, {"ws": "8.23.4"}),
                            ("0" * 64, {"ws": "8.23.4"}), (scope.PROVIDERS, {}),
                            (scope.PROVIDERS, {"ws": "8.23.1"}), (scope.PROVIDERS, {"ws": None})):
            with self.subTest(digest=digest, env=env), self.assertRaises(ValueError):
                scope.current_provider(digest, env)

    def test_historical_capture_is_replay_only(self):
        base = scope.HERE.parents[1] / "docs/research/results/data/REPO-REMOTE-011-20270101-001"
        record = json.loads((base / "receipt-range.json").read_bytes())
        scope.decision(record)
        for digest, patch in ((scope.PROVIDERS, {"ws": "8.23.4"}), (scope.ORIGINAL_PROVIDERS, {"ws": None}),
                              (scope.ORIGINAL_PROVIDERS, {"ws": "8.23.4"}), (scope.ORIGINAL_PROVIDERS, {"cpus": [2]})):
            wrong = deepcopy(record)
            wrong["providers_sha256"] = digest
            wrong["environment"].update(patch)
            with self.subTest(digest=digest, patch=patch), self.assertRaises(ValueError):
                scope.decision(wrong)

    def test_accounting(self):
        scope.audit(lane())
        for group in ("rows", "grants"):
            for name, row in lane()[group].items():
                for field in row:
                    if field == "elapsed_us" or (name == "runtime" and field != "major"):
                        continue
                    with self.subTest(group=group, phase=name, column=field):
                        wrong = lane()
                        wrong[group][name][field] += 1
                        with self.assertRaises(ValueError):
                            scope.audit(wrong)

    def test_bounded_grants(self):
        ledger = capture.Ledger()
        with self.assertRaises(ValueError):
            ledger.begin("replay1")
        ledger.begin("publish1")
        key = "a" * 64 + ".pack"
        for op, name in (("C", key), ("C", capture.REF)):
            with self.assertRaises(ValueError):
                ledger.allow(op, name)
        ledger.allow("G", capture.REF)
        for op, name in (("U", capture.REF), ("C", capture.REF), ("G", capture.REF), ("G", key)):
            with self.assertRaises(ValueError):
                ledger.allow(op, name)
        ledger.allow("C", key)
        ledger.allow("G", key)
        for op in ("C", "G", "U"):
            with self.assertRaises(ValueError):
                ledger.allow(op, key)
        with self.assertRaises(ValueError):
            ledger.begin("replay1")

    def test_no_diagnostics_in_record(self):
        for line in ("F\tstartup\t10\t9999", "P\tunexpected", "D\twarm\t1\t1\t1\t1\tunsafe"):
            proc = SimpleNamespace(stdin=StringIO(), stdout=StringIO(line + "\n"))
            trial = dict(rows={})
            with self.assertRaises(ValueError):
                capture.exchange(proc, SimpleNamespace(origin="private"), trial, capture.Ledger())
            self.assertEqual(trial, dict(rows={}))

    def test_row_encoding(self):
        rows = {}
        scope.parse(rows, ["guards", "4", "0", "0"])
        for bad in (["guards", "4", "0", "0"], ["scope", "3", "0", "-1"],
                    ["scope", "3", "0", "0", "0"], ["moved", "5", "2", "0" * 11]):
            with self.assertRaises(ValueError):
                scope.parse(rows, bad)
