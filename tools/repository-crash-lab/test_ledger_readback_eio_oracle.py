import unittest
from test_ledger_io_oracle import LedgerIoOracleTests
from ledger_readback_eio_oracle import witness,physical


class LedgerReadbackOracleTests(unittest.TestCase):
    def setUp(self):
        base=LedgerIoOracleTests()
        base.setUp()
        self.path=base.path
        self.calls=base.calls
        self.trace=base.trace

    def calls_with_read(self,fault):
        r=f"pread64(4<{self.path}>, " + ('0x1234, 384, 0) = -1 EIO (Input/output error)' if fault else '"x"..., 384, 0) = 384')
        return self.calls[:22]+[r]+self.calls[22:]

    def test_exact(self):
        for fault in (False,True):
            self.assertEqual(witness(self.trace(self.calls_with_read(fault)),self.path,fault)["readback_errno"],5 if fault else 0)

    def test_reject_wrong_errno_fd_or_order(self):
        calls=self.calls_with_read(True)
        for old,new in (("4<","9<"),("EIO (Input/output error)","ENOSPC (No space left on device)"),
                        (", 384, 0)",", 192, 0)"),("= -1 EIO (Input/output error)","= 384")):
            bad=calls.copy()
            bad[22]=bad[22].replace(old,new)
            with self.subTest(new=new),self.assertRaises(ValueError):
                witness(self.trace(bad),self.path,True)
        for bad in (calls[:22]+calls[23:],calls[:22]+[calls[22],calls[22]]+calls[23:],
                    calls[:21]+[calls[22],calls[21]]+calls[23:]):
            with self.assertRaises(ValueError):
                witness(self.trace(bad),self.path,True)

    def test_physical(self):
        fixture=b"a"*384
        self.assertTrue(physical(fixture+bytes(4096-384),fixture)["exact"])
        with self.assertRaises(ValueError):
            physical(bytes(4096),fixture)
