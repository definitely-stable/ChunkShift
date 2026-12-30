"""Guard the input policy, JIT positive control and completeness of staged tests."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from check_stage import CORE, PATCH, check, check_coverage, check_dumps, counts
from compose import remove_benchmark_access
from hosts import REPO
from stage_tests import SCANNER, scalar_probe, selected_pair


class StageTests(unittest.TestCase):
    def test_package_settings_reach_the_report_checker(self):
        with TemporaryDirectory() as work:
            root = Path(work) / "staged"
            for project in (CORE, PATCH):
                obj = root / project / "obj"
                obj.mkdir(parents=True)
                (obj / "project.assets.json").write_text("{}", encoding="utf-8")
            (root / "staging.json").write_text(
                '{"settings":{"dispatch":false,"integrity":true}}', encoding="utf-8")
            with (patch("check_stage.prepare"), patch("check_stage.packages.check_restore"),
                  patch("check_stage.subprocess.run"),
                  patch("check_stage.counts", side_effect=[1, 1, StopIteration]) as counter):
                # Stop at the third suite, before generating a corpus.
                with self.assertRaises(StopIteration):
                    check(Path(work), 1, None)
            self.assertEqual(["patch", "core-net8.0", "core-net10.0"],
                             [call.args[1] for call in counter.call_args_list])
            for call in counter.call_args_list:
                self.assertEqual(dict(dispatch=False, integrity=True), call.args[2])

    def test_require_the_named_regressions_even_in_a_green_suite(self):
        names = [f"Tests.{name}.Passed" for name in ("ApplyFailurePointTests", "ApplyInPlaceTests",
                 "ApplyRepeatedChunkTests", "ApplyChunkingCheckTests", "ApplyVectorTests", "CspApplyFuzzTests")]
        names += [f"Tests.PendingFileTests.{method}(existing: {exists})"
                  for method in ("DisposeFailure_PropagatesErrorAndDeletesUncommittedFile",
                                 "CommitCloseFailure_DisposalPreservesFirstErrorAndCleansUp")
                  for exists in (True, False)]
        names.append("Tests.PendingFileTests.DisposeFailure_DeleteFailureCannotReplaceCloseError")
        check_coverage(names, "patch", {})
        for i in range(len(names)):
            with self.assertRaises(ValueError):
                check_coverage(names[:i] + names[i + 1:], "patch", {})
        with self.assertRaises(ValueError):
            check_coverage(names + [names[-2]], "patch", {})

    def test_wrong_core_test_scope(self):
        names = ["Tests.ScannerDifferentialFuzzTests.Passed"]
        check_coverage(names, "core-net8.0", dict(dispatch=False, integrity=False))
        for option in ("dispatch", "integrity"):
            with self.assertRaisesRegex(ValueError, "wrong scope"):
                check_coverage(names, "core-net8.0", dict(dispatch=False, integrity=False) | {option: True})

    def test_seeded_fuzz_requires_the_requested_cases_and_donor_regression(self):
        seeds = [8, 22058]
        csm = "Tests.CsmReaderFuzzTests.MutatedManifests_AreClassifiedWithinBoundsAndConsistently"
        csp = "Tests.CspApplyFuzzTests.MutatedPatches_AreClassifiedWithinBoundsAndConsistently"
        zstd = "Tests.ZstdFrameFuzzTests.MutatedFrames_AreMalformedOrDecodeWithinTheDestination"
        donor = "Tests.CspApplyFuzzTests.ValidReplacementTarget_UsesItsOwnPinnedDigest"
        for suite, methods, extra in (("csm-fuzz", [csm], []), ("csp-fuzz", [csp, zstd], [donor])):
            names = [f"{method}(seed: {s})" for method in methods for s in seeds] + extra
            check_coverage(names, suite, {}, seeds)
            for i in range(len(names)):
                with self.assertRaises(ValueError):
                    check_coverage(names[:i] + names[i + 1:], suite, {}, seeds)
            for wrong in (names + names[:1], [n.replace("22058", "22057") for n in names]):
                with self.assertRaises(ValueError):
                    check_coverage(wrong, suite, {}, seeds)

    def test_patch_creation_must_run_the_dump_generator(self):
        trial = "Tests.PatchCreationTests.ScenarioPatches_AreDumpedWhenTheEnvironmentVariableIsSet"
        check_coverage([trial], "create", {})
        for wrong in ([], [trial, trial], ["Tests.PatchCreationTests.Other"]):
            with self.assertRaisesRegex(ValueError, "wrong patch generation test"):
                check_coverage(wrong, "create", {})

    def test_only_the_benchmark_friend_is_removed(self):
        for name in ("ChunkShift", "ChunkShift.Patching"):
            project = (REPO / "src" / name / (name + ".csproj")).read_bytes().replace(b"\r\n", b"\n")
            result = remove_benchmark_access(project)
            self.assertNotIn(b"ChunkShift.Benchmarks", result)
            self.assertIn(f'<InternalsVisibleTo Include="{name}.Tests" />'.encode(), result)
            self.assertEqual(1, result.count(b"InternalsVisibleTo"))
            for bad in (result, project + project, project + b"ChunkShift.Benchmarks"):
                with self.assertRaisesRegex(ValueError, "benchmark access"):
                    remove_benchmark_access(bad)

    def test_scalar_keeps_the_positive_control(self):
        before = (REPO / SCANNER).read_bytes()
        after = scalar_probe(before)
        self.assertIn(b'method {STATE}(" not in jit', after)
        self.assertIn(b'method {RESOLVER}(" in jit):', after)
        self.assertIn(b'row.pop("avx2") is not avx2', after)
        for bad in (before + before, after):
            with self.assertRaisesRegex(ValueError, "scanner harness"):
                scalar_probe(bad)

    def test_reduction_settings(self):
        settings = dict(integrity=False, dispatch=False, io=False, cleanup=True,
                        clearing="none", blake="3.0.2", zstd="0.8.8")
        pair = dict(revision="abc", **settings)
        product = dict(base="abc", settings=settings)
        self.assertEqual(settings, selected_pair(pair, product))
        for bad in (dict(revision="def"), dict(dispatch=True), dict(io=True)):
            with self.assertRaisesRegex(ValueError, "wrong package"):
                selected_pair(pair | bad, product)
        for bad in (dict(io=True), dict(blake="3.1.0"), dict(clearing="full"), dict(cleanup=False),
                    dict(writer="c")):
            with self.assertRaisesRegex(ValueError, "unexpected package"):
                selected_pair(pair | bad, product | dict(settings=settings | bad))

    def test_missing_extra_or_truncated_frame_seed(self):
        with TemporaryDirectory() as work:
            folder = Path(work)
            first = folder / "frames-1a.jsonl"
            lines = [b'{"file":"frame-1a-0.zst"}\n', b'{"file":"frame-1a-1.zst"}\n']
            first.write_bytes(b"".join(lines))
            for i in range(2):
                (folder / f"frame-1a-{i}.zst").touch()
            self.assertEqual(2, check_dumps(folder, "frames", [26], ".zst", 2)[first.name]["rows"])
            for seeds, count in (([26, 27], 2), ([27], 2), ([26], 3)):
                with self.assertRaisesRegex(ValueError, "seeds|incomplete"):
                    check_dumps(folder, "frames", seeds, ".zst", count)
            first.write_bytes(lines[0] * 2)
            with self.assertRaisesRegex(ValueError, "duplicate"):
                check_dumps(folder, "frames", [26], ".zst")
            first.write_bytes(lines[0])
            with self.assertRaisesRegex(ValueError, "files and verdicts differ"):
                check_dumps(folder, "frames", [26], ".zst")
            first.write_bytes(lines[0] + lines[1].replace(b"-1.zst", b"-2.zst"))
            (folder / "frame-1a-1.zst").rename(folder / "frame-1a-2.zst")
            with self.assertRaisesRegex(ValueError, "frame iteration"):
                check_dumps(folder, "frames", [26], ".zst", 2)
            first.write_bytes(b"")
            with self.assertRaisesRegex(ValueError, "incomplete"):
                check_dumps(folder, "frames", [26], ".zst")

    def test_skipped_empty_or_duplicate_result(self):
        with TemporaryDirectory() as work:
            path = Path(work) / "test.trx"
            row = '<UnitTestResult outcome="Passed"/>'
            template = ('<TestRun><Results>{}</Results>'
                        '<Counters total="1" executed="1" passed="1"/></TestRun>')
            path.write_text(template.format(row), encoding="utf-8")
            self.assertEqual(1, counts(path))
            for bad in ("", row + row, row.replace("Passed", "NotExecuted")):
                path.write_text(template.format(bad), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "missing or failed"):
                    counts(path)
