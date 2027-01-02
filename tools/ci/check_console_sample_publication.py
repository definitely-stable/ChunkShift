#!/usr/bin/env python3
"""Exercise the built console sample as a real package-consuming process."""

import argparse
from pathlib import Path
import subprocess
import tempfile
import unittest


class PublicationTests(unittest.TestCase):
    dll: Path

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.directory = Path(work.name)
        self.source = self.directory / "source.bin"
        self.source.write_bytes(b"sample publication regression")
        self.other = self.directory / "other.bin"
        self.other.write_bytes(b"different content")

    def console(self, *args):
        return subprocess.run(["dotnet", str(self.dll), *map(str, args)],
                              cwd=self.directory, capture_output=True, text=True, check=False,
                              timeout=30)

    def test_create_verify_and_no_clobber(self):
        # Valid component lengths on the Linux package-smoke runner (255 bytes).
        for name in ("ordinary.csm", "a" * 250, "\u754c" * 80):
            with self.subTest(basename=name):
                destination = self.directory / name
                created = self.console("create", self.source, destination)
                self.assertEqual(0, created.returncode,
                                 f"{created.stderr}; destination exists={destination.exists()}")
                self.assertIn("manifest-id=", created.stdout)
                manifest = destination.read_bytes()
                self.assertTrue(manifest)
                verified = self.console("verify", self.source, destination)
                self.assertEqual(0, verified.returncode, verified.stderr)
                self.assertIn("valid=true", verified.stdout)
                before = set(self.directory.iterdir())
                denied = self.console("create", self.other, destination)
                self.assertEqual(2, denied.returncode, denied.stderr)
                self.assertEqual(manifest, destination.read_bytes())
                self.assertEqual(before, set(self.directory.iterdir()))
                self.assertFalse(any(path.name.endswith(".tmp") for path in before))

    def test_missing_source_leaves_no_reservation_or_stage(self):
        before = set(self.directory.iterdir())
        for name in ("missing.csm", "b" * 250, "\u754c" * 80):
            with self.subTest(basename=name):
                failed = self.console("create", self.directory / "absent.bin", self.directory / name)
                self.assertEqual(2, failed.returncode, failed.stderr)
                self.assertEqual(before, set(self.directory.iterdir()))

    def test_missing_source_same_destination_leaves_no_reservation(self):
        before = set(self.directory.iterdir())
        absolute = self.directory / "same-absent.csm"
        for source, destination in ((absolute, absolute),
                                    ("./relative-absent.csm", "relative-absent.csm")):
            with self.subTest(source=source, destination=destination):
                failed = self.console("create", source, destination)
                self.assertEqual(2, failed.returncode, failed.stdout + failed.stderr)
                self.assertEqual("", failed.stdout)
                self.assertEqual(before, set(self.directory.iterdir()))

    def test_existing_source_same_destination_keeps_original_bytes(self):
        before = set(self.directory.iterdir())
        original = self.source.read_bytes()
        denied = self.console("create", self.source, self.source)
        self.assertEqual(2, denied.returncode, denied.stdout + denied.stderr)
        self.assertEqual("", denied.stdout)
        self.assertEqual(original, self.source.read_bytes())
        self.assertEqual(before, set(self.directory.iterdir()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dll", type=Path)
    args = parser.parse_args()
    PublicationTests.dll = args.dll.resolve(strict=True)
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(PublicationTests)
    return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
