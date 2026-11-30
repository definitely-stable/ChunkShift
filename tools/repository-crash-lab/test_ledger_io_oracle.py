import unittest
from pathlib import Path
from ledger_io_oracle import witness


class LedgerIoOracleTests(unittest.TestCase):
    def setUp(self):
        self.path = Path("/private/intent.lab")
        p, d = str(self.path), str(self.path.parent)
        po = f'openat(AT_FDCWD, "{d}", O_RDONLY|O_DIRECTORY|O_CLOEXEC) = 3<{d}>'
        pc = f'close(3<{d}>) = 0'
        self.calls = [po,
            f'openat(AT_FDCWD, "{p}", O_RDWR|O_CREAT|O_EXCL|O_CLOEXEC, 0666) = 4<{p}>',
            f'fsync(4<{p}>) = 0',f'close(4<{p}>) = 0',
            f'openat(AT_FDCWD, "{p}", O_RDONLY|O_CLOEXEC) = 4<{p}>',f'close(4<{p}>) = 0',
            f'fsync(3<{d}>) = 0',pc]
        for offset in (0,192):
            self.calls.extend([po,f'openat(AT_FDCWD, "{p}", O_RDWR|O_CLOEXEC) = 4<{p}>',
                f'pwrite64(4<{p}>, "x"..., 192, {offset}) = 192',
                f'fsync(4<{p}>) = 0',f'close(4<{p}>) = 0',
                f'openat(AT_FDCWD, "{p}", O_RDONLY|O_CLOEXEC) = 4<{p}>',f'close(4<{p}>) = 0',pc])

    def trace(self,calls):
        return ["\n".join(f"1.{i:06d} {call}" for i,call in enumerate(calls,1))]

    def test_exact(self):
        self.assertEqual(witness(self.trace(self.calls),self.path),dict(
            exclusive_create=True,file_fsyncs=3,native_closes=6,append_offsets=[0,192],
            parent_fsyncs=1,parent_closes=3))

    def test_missing_and_invalid(self):
        for i in range(len(self.calls)):
            with self.subTest(missing=i),self.assertRaises(ValueError):
                witness(self.trace(self.calls[:i]+self.calls[i+1:]),self.path)
        for i,old,new in ((0,"O_DIRECTORY","O_TRUNC"),(1,"O_EXCL","O_TRUNC"),
                          (2,"= 0","= -1 EIO (Input/output error)"),
                          (6,"= 0","= -1 EIO (Input/output error)"),
                          (6,"3<","9<"),(10,"= 192","= 191"),
                          (11,"4<","9<"),(18,", 192)",", 0)"),
                          (23,"= 0","= -1 EIO (Input/output error)")):
            calls = self.calls.copy()
            calls[i] = calls[i].replace(old,new)
            with self.subTest(i=i),self.assertRaises(ValueError):
                witness(self.trace(calls),self.path)

    def test_reordered_parent_and_unreported_open_failure(self):
        for left,right in ((5,6),(7,8),(14,15),(22,23)):
            calls = self.calls.copy()
            calls[left],calls[right] = calls[right],calls[left]
            # Consecutive close/open may have the same kind but not the same target.
            with self.subTest(left=left),self.assertRaises(ValueError):
                witness(self.trace(calls),self.path)
        for target in (self.path,self.path.parent):
            bad = f'openat(AT_FDCWD, "{target}", O_RDONLY) = -1 EIO (Input/output error)'
            with self.subTest(target=target),self.assertRaises(ValueError):
                witness(self.trace([bad]+self.calls),self.path)

    def test_live_descriptor_alias(self):
        calls = self.calls.copy()
        for i in range(1,4):
            calls[i] = calls[i].replace("4<","3<")
        with self.assertRaises(ValueError):
            witness(self.trace(calls),self.path)

    def test_native_fsync_failure_exact(self):
        calls = self.calls[:20] + [self.calls[20],self.calls[23]]
        calls[19] = calls[19].replace("= 0","= -1 EIO (Input/output error)")
        self.assertEqual(witness(self.trace(calls),self.path,fault=True),dict(
            exclusive_create=True,file_fsyncs=2,native_closes=5,append_offsets=[0,192],
            parent_fsyncs=1,parent_closes=3,failed_fsync_errno=5))
        with self.assertRaises(ValueError):
            witness(self.trace(calls),self.path)
        with self.assertRaises(ValueError):
            witness(self.trace(self.calls),self.path,fault=True)
        for old,new in (("EIO (Input/output error)","ENOSPC (No space left on device)"),
                        ("4<","9<"),("-1 EIO (Input/output error)","0")):
            altered = calls.copy()
            altered[19] = altered[19].replace(old,new)
            with self.subTest(new=new),self.assertRaises(ValueError):
                witness(self.trace(altered),self.path,fault=True)
        with self.assertRaises(ValueError):
            witness(self.trace(calls[:-1]+self.calls[21:]),self.path,fault=True)
