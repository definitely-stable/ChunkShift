"""Reject partial package observations before considering a measurement."""
from copy import deepcopy
from itertools import product
import unittest

import hygiene
from collect import check_processors
from hosts import REPO
from qualify import check_archives, check_contract, check_scope
from smoke import report_isa


class QualificationTests(unittest.TestCase):
    def test_sequential_fallback_is_not_a_positional_observation(self):
        for group, minimum in (("workers", 4), ("hygiene", 2), ("verify", 2)):
            with self.assertRaises(ValueError):
                check_processors(group, minimum - 1)
            check_processors(group, minimum)
        check_processors("pair", 1)

    def test_agreeing_reports_can_still_test_the_wrong_scope(self):
        settings = dict(blake="3.0.2", zstd="0.8.8", cleanup=True, clearing="none",
                        io=False, dispatch=False, integrity=False)
        pair = dict(revision="abc", **settings)
        source = dict(base="abc", settings=settings)
        check_scope(pair, source, "abc", "cleanup")
        with self.assertRaisesRegex(ValueError, "revision"):
            check_scope(pair, source, "def", "cleanup")
        for mode in ("dispatch", "integrity", "dispatch-integrity"):
            with self.assertRaisesRegex(ValueError, "requested scope"):
                check_scope(pair, source, "abc", mode)
        with self.assertRaisesRegex(ValueError, "requested scope"):
            check_scope(pair | dict(io=True), source, "abc", "cleanup")

    def test_return_variants_reject_new_or_missing_lease_sites(self):
        source = (REPO / hygiene.VERIFIER).read_text(encoding="utf-8")
        full = hygiene.verifier(source, "full")
        prefix = hygiene.verifier(source, "touched")
        self.assertEqual(full.count("clearArray: true"), 4)
        self.assertEqual(prefix.count("AsSpan(0, touched).Clear()"), 3)
        self.assertIn("probe.AsSpan(0, 1).Clear()", prefix)
        self.assertEqual(prefix.count("touched = Math.Max("), 3)
        for altered in (source.replace("buffers.Return(previous);", ""), source + "    buffers.Return(buffer);\n"):
            for value in ("full", "touched"):
                with self.assertRaisesRegex(ValueError, "owners"):
                    hygiene.verifier(altered, value)
        with self.assertRaisesRegex(ValueError, "drift"):
            hygiene.verifier(source.replace("if (range.Bytes > buffer.Length)", "if (true)"), "touched")

    def test_incomplete_coverage(self):
        results = {f"{p}-to-{c}/{tfm}": (
            dict(manifest=48, scan=24, plan=4, apply=112) if tfm == "net10.0" else dict(manifest=48, scan=24))
            for p, c, tfm in product(("baseline", "candidate"), ("baseline", "candidate", "old-client"),
                                     ("net8.0", "net10.0"))}
        check_contract(results)
        bad = deepcopy(results)
        bad["baseline-to-old-client/net10.0"]["apply"] -= 2
        with self.assertRaisesRegex(ValueError, "incomplete"):
            check_contract(bad)
        bad = deepcopy(results)
        bad["candidate-to-second-client/net8.0"] = bad.pop("candidate-to-old-client/net8.0")
        with self.assertRaisesRegex(ValueError, "incomplete"):
            check_contract(bad)

    def test_changed_package(self):
        pair = dict(version="v", packages={"ChunkShift": {"sha256": "a"},
                                          "ChunkShift.Patching": {"sha256": "b"}})
        graph = {"ChunkShift/v": "a", "ChunkShift.Patching/v": "b"}
        check_archives(graph, pair)
        with self.assertRaisesRegex(ValueError, "substitution"):
            check_archives(graph | {"ChunkShift/v": "x"}, pair)

    def test_diagnostics_require_one_anchor(self):
        anchor = b"string? evidencePath = ParseEvidencePath(args);"
        self.assertTrue(report_isa(anchor).endswith(anchor))
        for bad in (b"", anchor * 2):
            with self.assertRaisesRegex(ValueError, "unrecognized"):
                report_isa(bad)
