import unittest
from pathlib import Path
from ledger_io_oracle import witness


class LedgerIoOracleTests(unittest.TestCase):
    def setUp(self):
        self.path = Path("/private/intent.lab")
        p = str(self.path)
        self.calls = [
            f'openat(AT_FDCWD, "{p}", O_RDWR|O_CREAT|O_EXCL|O_CLOEXEC, 0666) = 4<{p}>',
            f'fsync(4<{p}>) = 0',f'close(4<{p}>) = 0',
            f'openat(AT_FDCWD, "{p}", O_RDONLY|O_CLOEXEC) = 4<{p}>',f'close(4<{p}>) = 0']
        for offset in (0,192):
            self.calls.extend([f'openat(AT_FDCWD, "{p}", O_RDWR|O_CLOEXEC) = 4<{p}>',
                f'pwrite64(4<{p}>, "x"..., 192, {offset}) = 192',
                f'fsync(4<{p}>) = 0',f'close(4<{p}>) = 0',
                f'openat(AT_FDCWD, "{p}", O_RDONLY|O_CLOEXEC) = 4<{p}>',f'close(4<{p}>) = 0'])

    def trace(self,calls):
        return ["\n".join(f"1.{i:06d} {call}" for i,call in enumerate(calls,1))]

    def test_exact(self):
        self.assertEqual(witness(self.trace(self.calls),self.path)["append_offsets"],[0,192])

    def test_missing_and_invalid(self):
        for i in range(len(self.calls)):
            with self.subTest(missing=i),self.assertRaises(ValueError):
                witness(self.trace(self.calls[:i]+self.calls[i+1:]),self.path)
        for i,old,new in ((0,"O_EXCL","O_TRUNC"),(1,"= 0","= -1 EIO (Input/output error)"),
                          (6,"= 192","= 191"),(7,"4<","9<"),(12,", 192)",", 0)"),
                          (16,"= 0","= -1 EIO (Input/output error)")):
            calls = self.calls.copy()
            calls[i] = calls[i].replace(old,new)
            with self.subTest(i=i),self.assertRaises(ValueError):
                witness(self.trace(calls),self.path)
