import unittest
from compression_a2_4c import launch_order,physical_lane,accelerated,VARIANTS,reference_table

class CrcPilotTests(unittest.TestCase):
    def test_balanced_orders(self):
        rows=list(launch_order())
        self.assertEqual(len(rows),32)
        for mode in ("first","warmed"):
            for v in VARIANTS:
                self.assertEqual(sorted(r[2] for r in rows if r[1]==mode and r[3]==v),[0,1,2,3])
            pairs=[]
            for block in range(4):
                order=[r[3] for r in rows if r[0]==block and r[1]==mode]
                pairs.extend(zip(order,order[1:]))
            self.assertEqual(len(set(pairs)),12)
    def test_symmetric_variants(self):
        self.assertEqual([physical_lane(v) for v in VARIANTS],["C0","C0","C1","C1"])
        self.assertEqual([accelerated(v) for v in VARIANTS],[False,True,False,True])
    def test_independent_crc(self):
        c=0xffffffff;t=reference_table()
        for b in b"123456789":c=t[(c^b)&255]^(c>>8)
        self.assertEqual(c^0xffffffff,0xe3069283)
if __name__=="__main__":unittest.main()
