import struct
import unittest
from ledger_fsync_eio_oracle import extent_zero, physical_witness


class LedgerFsyncEioOracleTests(unittest.TestCase):
    def extent(self):
        return bytearray(struct.pack("<QQIIIIQQQQQIIII",0,4096,0,1,1,0,
                                    0,8192,4096,0,0,1,0,0,0))

    def test_single_block(self):
        self.assertEqual(extent_zero(self.extent()),8192)
        for offset in (0,8,16,20,24,28,32,40,48,56,64,72,76,80,84):
            b=self.extent()
            b[offset]^=2
            with self.subTest(offset=offset),self.assertRaises(ValueError):
                extent_zero(b)

    def test_physical_prefix_and_second(self):
        fixture=b"a"*192+b"b"*192
        good=fixture+bytes(4096-384)
        failed=fixture[:192]+bytes(4096-192)
        self.assertTrue(physical_witness(good,fixture,False)["second_equal"])
        self.assertFalse(physical_witness(failed,fixture,True)["second_equal"])
        for block,fault in ((good,True),(failed,False),(b"x"+failed[1:],True),(failed[:-1],True)):
            with self.subTest(fault=fault,length=len(block)),self.assertRaises(ValueError):
                physical_witness(block,fixture,fault)
