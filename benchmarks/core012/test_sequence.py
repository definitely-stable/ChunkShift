"""Use the actual reviewed inputs and reject incomplete sequential comparisons."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import sequence
from check_stage import check_coverage
from collect import check_sequence
from pack import REPO, sha
from qualify import check_scope
from stage_tests import selected_pair


class SequenceTests(unittest.TestCase):
    settings = dict(blake="3.0.2", zstd="0.8.8", cleanup=True, clearing="none",
                    io=False, dispatch=False, integrity=True, sequential=True)

    @patch.dict(os.environ, GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.autocrlf", GIT_CONFIG_VALUE_0="true")
    def test_only_the_reviewed_files_change(self):
        for change, expected in ((sequence.product, sequence.PRODUCT), (sequence.tests, sequence.TESTS)):
            with self.subTest(change=change.__name__), TemporaryDirectory() as work:
                root = Path(work)
                for name, (old, _) in expected.items():
                    target = root / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes((REPO / name).read_bytes())
                    self.assertEqual(old, sha(target))
                (root / "control").write_bytes(b"untouched")
                self.assertEqual(expected, change(root)["changes"])
                self.assertEqual(b"untouched", (root / "control").read_bytes())
                for name, (_, new) in expected.items():
                    self.assertEqual(new, sha(root / name))
                with self.assertRaisesRegex(ValueError, "unrecognized"):
                    change(root)
                if change == sequence.product:
                    name = "src/ChunkShift/Manifest/CsmIntegrityVerifier.cs"
                    sequential = b"private static async Task<ManifestVerificationResult> VerifySequentialAsync("
                    parallel = b"private sealed class ParallelSlices"
                    actual = (root / name).read_bytes()
                    original = (REPO / name).read_bytes()
                    self.assertNotIn(parallel, actual)
                    self.assertIn(sequential, actual)
                    kept = original.partition(sequential)[2].partition(parallel)[0].rstrip()
                    self.assertEqual(kept + b"\n}", actual.partition(sequential)[2].rstrip())

    def test_positional_and_sequential_packages_are_not_interchangeable(self):
        outputs = {path: new for path, (_, new) in sequence.PRODUCT.items()}
        source = dict(base="abc", settings=self.settings, outputs=outputs)
        pair = dict(revision="abc", **self.settings)
        check_scope(pair, source, "abc", sequence.SCOPE)
        selected_pair(pair, source)
        check_sequence(pair, "abc", "verify", 30)
        check_sequence(pair, "abc", "pair", 10)
        with self.assertRaisesRegex(ValueError, "requested scope"):
            check_scope(pair, source, "abc", "integrity")
        with self.assertRaisesRegex(ValueError, "unexpected sequential source"):
            check_scope(pair, source | {"outputs": {}}, "abc", sequence.SCOPE)
        for key in ("integrity", "sequential"):
            with self.assertRaises(ValueError):
                selected_pair(pair | {key: False}, source)
        for field, value in (("revision", "other"), ("sequential", False), ("dispatch", True), ("integrity", False),
                             ("writer", "b"), ("clearing", "full"), ("io", True), ("blake", "3.1.0")):
            with self.assertRaises(ValueError):
                check_sequence(pair | {field: value}, "abc", "verify", 30)
        for blocks in (10, 29, 31):
            with self.assertRaisesRegex(ValueError, "thirty"):
                check_sequence(pair, "abc", "verify", blocks)

    def test_no_missing_or_duplicate_threshold_or_parallel_substitution(self):
        prefix = "ChunkShift.Tests.Manifest."
        buffer = prefix + "VerifyIntegrityBufferTests."
        public = prefix + "VerifyContentIntegrityTests."
        names = ["Tests.ScannerDifferentialFuzzTests.Passed",
                 public + "DeclaredDifferenceD1_FixedSliceManifest_AcceptedOnlyByIntegrityOnly"]
        names.extend(public + f"ValidAndMutatedLargeFile_VerifiesOnlyTheRequestedSuffix({i})" for i in range(3))
        names.extend(buffer + "ReadOnlyFile_" + case for case in sequence.file_cases())
        self.assertEqual(len(names), 39)
        check_coverage(names, "core-net8.0", self.settings)
        for i in range(len(names)):
            with self.assertRaises(ValueError):
                check_coverage(names[:i] + names[i + 1:], "core-net8.0", self.settings)
        for other in (names[-1], buffer + "Parallel_PositionedReadFailure_JoinsWorkersAndReturnsBuffers"):
            with self.assertRaises(ValueError):
                check_coverage(names + [other], "core-net10.0", self.settings)
        with self.assertRaisesRegex(ValueError, "missing Parallel"):
            check_coverage(names, "core-net10.0", self.settings | dict(sequential=False))
