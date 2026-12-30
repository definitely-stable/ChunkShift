"""Guard the input policy, JIT positive control and completeness of staged tests."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from check_stage import check_dumps, counts
from compose import remove_benchmark_access
from hosts import REPO
from stage_tests import SCANNER, scalar_probe, selected_pair


class StageTests(unittest.TestCase):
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
        for bad in (dict(io=True), dict(blake="3.1.0"), dict(clearing="full"), dict(cleanup=False)):
            with self.assertRaisesRegex(ValueError, "unexpected package"):
                selected_pair(pair | bad, product | dict(settings=settings | bad))

    def test_missing_extra_or_truncated_frame_seed(self):
        with TemporaryDirectory() as work:
            folder = Path(work)
            first = folder / "frames-1a.jsonl"
            first.write_bytes(b"{}\n{}\n")
            self.assertEqual(2, check_dumps(folder, "frames", [26], 2)[first.name]["rows"])
            for seeds, count in (([26, 27], 2), ([27], 2), ([26], 3)):
                with self.assertRaisesRegex(ValueError, "seeds|incomplete"):
                    check_dumps(folder, "frames", seeds, count)
            first.write_bytes(b"")
            with self.assertRaisesRegex(ValueError, "incomplete"):
                check_dumps(folder, "frames", [26])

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
