import unittest
from compression_a2_4a import launch_order,workspace,physical_lane,VARIANTS

class ReusePilotTests(unittest.TestCase):
    def test_six_balanced_permutations(self):
        rows=list(launch_order())
        self.assertEqual(len(rows),36)
        for mode in ("first","warmed"):
            for variant in VARIANTS:
                self.assertEqual(sorted(r[2] for r in rows if r[1]==mode and r[3]==variant),[0,0,1,1,2,2])
            pairs=[]
            for block in range(6):
                order=[r[3] for r in rows if r[0]==block and r[1]==mode]
                pairs.extend(zip(order,order[1:]))
            self.assertEqual(len(set(pairs)),6)
            self.assertTrue(all(pairs.count(p)==2 for p in set(pairs)))

    def test_workspace(self):
        r=dict(images={"C1":{"representation":"compressed"}},
               stored_frames=[dict(raw_bytes=262144,stored_bytes=262144,encoding=0),
                              dict(raw_bytes=65536,stored_bytes=17,encoding=1)])
        self.assertEqual(workspace(r),262161)
        r["images"]["C1"]["representation"]="raw"
        self.assertEqual(workspace(r),0)

    def test_physical_lane(self):
        self.assertEqual([physical_lane(v) for v in VARIANTS],["C0","C1","C1"])

if __name__=="__main__":unittest.main()
