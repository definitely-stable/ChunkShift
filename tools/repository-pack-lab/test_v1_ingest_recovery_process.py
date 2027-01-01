"""Negative controls for the managed ingest process oracle using only Python fixtures."""
from pathlib import Path
import tempfile
import unittest

from v1_ingest_recovery_process import inspect
from v1_repository_process import independent, _read_ref
from v1_vectors import encode


class IngestRecoveryOracleTests(unittest.TestCase):
    def fixture(self, value):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        path = Path(work.name)
        independent(path, [encode("raw", 2, bytes(range(32)), [(bytes([value]), None)])])
        return path, _read_ref(path, 1)

    def test_require_the_original_generation_and_exact_logical_key(self):
        path, head = self.fixture(0)
        inspect(path, 1, head)
        with self.assertRaises(RuntimeError):
            inspect(path, 1, "00" * 32)
        other, changed = self.fixture(1)
        with self.assertRaises(RuntimeError):
            inspect(other, 1, changed)

    def test_reject_changed_membership_index_and_payload(self):
        path, head = self.fixture(0)
        for pattern in ("*.root", "idx-*/*.gix", "*.pack"):
            file = next(path.glob(pattern))
            data = file.read_bytes()
            file.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
            with self.subTest(pattern=pattern), self.assertRaises(ValueError):
                inspect(path, 1, head)
            file.write_bytes(data)
        inspect(path, 1, head)


if __name__ == "__main__":
    unittest.main()
