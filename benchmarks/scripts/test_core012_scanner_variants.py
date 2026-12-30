"""Frozen-input, factor isolation and no-partial-mutation controls."""

import hashlib
import importlib.util
import itertools
from pathlib import Path
import shutil
import tempfile
import unittest

SCRIPT = Path(__file__).with_name("core012_scanner_variants.py")
SPEC = importlib.util.spec_from_file_location("core012_scanner_variants", SCRIPT)
v = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(v)


class ScannerVariantsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / v.CHUNKING).mkdir(parents=True)
        for path in v.ORIGINAL:
            shutil.copyfile(path, self.root / path)
        self.original = self.snapshot()

    def snapshot(self):
        return {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

    def test_default_is_identical(self):
        info = v.generate(self.root)
        self.assertEqual(info["factors"], {"io": "new", "cut": "auto", "clear": "none"})
        self.assertEqual(info["diff"], "")
        self.assertEqual(self.original, self.snapshot())

    def test_independent_factors(self):
        combinations = set()
        for io, cut, clear in itertools.product(v.IOS, v.CUTS, v.CLEARS):
            with self.subTest(io=io, cut=cut, clear=clear):
                for path, data in self.original.items():
                    (self.root / path).write_bytes(data)
                info = v.generate(self.root, io, cut, clear)
                result = self.snapshot()
                self.assertEqual(result.keys(), self.original.keys())
                for path, data in result.items():
                    recorded = info["files"][path.as_posix()]
                    self.assertEqual(recorded["variantSha256"], hashlib.sha256(data).hexdigest())
                    if path not in (v.STATE, v.KERNEL):
                        self.assertEqual(data, self.original[path])

                state = hashlib.sha256(result[v.STATE]).hexdigest()
                self.assertEqual(state, v.SCALAR if cut == "scalar" else v.ORIGINAL[v.STATE])
                kernel = result[v.KERNEL].decode("utf-8")
                combinations.add((state, v.sha(kernel)))
                self.assertEqual(kernel.count("ArrayPool<byte>.Shared.Return("), 1)
                # Reversing only the designated clearing edits must reproduce
                # the exact old or new kernel, including every other line.
                if clear == "full":
                    self.assertEqual(kernel.count(", clearArray: true"), 1)
                    kernel = kernel.replace(", clearArray: true", "")
                elif clear == "touched":
                    self.assertLess(kernel.index("highWater = Math.Max"), kernel.index("await source"))
                    self.assertLess(kernel.index("finally"), kernel.index("highWater).Clear()"))
                    self.assertLess(kernel.index("highWater).Clear()"), kernel.index(".Return(buffer)"))
                    for line in ("        int highWater = 0;",
                                 "                highWater = Math.Max(highWater, checked(filled + requested));",
                                 "            buffer.AsSpan(0, highWater).Clear();"):
                        self.assertEqual(kernel.count(line), 1)
                        kernel = kernel.replace(line + "\n", "")
                self.assertEqual(v.sha(kernel), v.OLD_IO if io == "old" else v.ORIGINAL[v.KERNEL])
        self.assertEqual(len(combinations), 12)

    def test_drift_rejects_before_writing_either_file(self):
        for path, data in self.original.items():
            with self.subTest(path=path):
                (self.root / path).write_bytes(data + b"\n")
                before = self.snapshot()
                with self.assertRaisesRegex(ValueError, "SHA drift"):
                    v.generate(self.root, "old", "scalar", "full")
                self.assertEqual(before, self.snapshot())
                (self.root / path).write_bytes(data)

    def test_unknown_factor_and_reused_copy_fail(self):
        with self.assertRaises(ValueError):
            v.generate(self.root, clear="partial")
        self.assertEqual(self.original, self.snapshot())
        v.generate(self.root, "old", "scalar", "touched")
        modified = self.snapshot()
        with self.assertRaisesRegex(ValueError, "SHA drift"):
            v.generate(self.root)
        self.assertEqual(modified, self.snapshot())


if __name__ == "__main__":
    unittest.main()
