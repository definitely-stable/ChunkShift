"""Reject partial package observations before considering a measurement."""
from copy import deepcopy
from itertools import product
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import hygiene
from collect import check_encoders, check_processors
from hosts import REPO
from pack import ENCODERS, WRITER, apply_writer, sha
from qualify import check_archives, check_contract, check_scope
from smoke import report_isa


class QualificationTests(unittest.TestCase):
    @patch.dict(os.environ, GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.autocrlf", GIT_CONFIG_VALUE_0="true")
    def test_writer_uses_exact_reviewed_diff(self):
        patches = REPO / "benchmarks/experiments/core012-writer"
        for lane in ("b", "c"):
            with TemporaryDirectory() as tmp:
                root = Path(tmp)
                source = root / WRITER
                source.parent.mkdir(parents=True)
                original = (REPO / WRITER).read_bytes()
                source.write_bytes(original)
                diff = patches / (lane.upper() + ".patch")
                with self.assertRaisesRegex(ValueError, "unrecognized"):
                    apply_writer(root, diff, "c" if lane == "b" else "b")
                self.assertEqual(original, source.read_bytes())
                change = apply_writer(root, diff, lane)
                self.assertEqual({WRITER: [ENCODERS["a"], ENCODERS[lane]]}, change["changes"])
                self.assertEqual(ENCODERS[lane], sha(source))
                with self.assertRaisesRegex(ValueError, "unrecognized"):
                    apply_writer(root, diff, lane)

    def test_writer_cannot_change_a_second_factor_or_reuse_a_version(self):
        settings = dict(blake="3.0.2", zstd="0.8.8", cleanup=True, clearing="none",
                        io=False, dispatch=False, integrity=False)
        graphs = {}
        for name in ("selected", "b", "c"):
            variant = settings if name == "selected" else settings | dict(writer=name)
            pair = dict(revision="abc", version=name, **variant)
            graphs[name] = dict(pair=pair)
            source = dict(base="abc", settings=variant)
            check_scope(pair, source, "abc", "cleanup", variant.get("writer", "a"))
            if name != "selected":
                with self.assertRaisesRegex(ValueError, "requested scope"):
                    check_scope(pair, source, "abc", "cleanup")
        check_encoders(graphs, "abc")
        for change in (dict(version="selected"), dict(revision="def"), dict(writer="c"), dict(io=True),
                       dict(blake="3.1.0"), dict(zstd="0.9.1"), dict(integrity=True), dict(dispatch=True)):
            altered = deepcopy(graphs)
            altered["b"]["pair"].update(change)
            with self.assertRaises(ValueError):
                check_encoders(altered, "abc")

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
