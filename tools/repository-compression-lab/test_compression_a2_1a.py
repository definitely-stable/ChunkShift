"""Fail-closed tests of the read pilot accounting."""
import copy
import unittest
from compression_a2_1a import schedule,launch_order,check_sample,expected_reads,PHASE

def phase(n):
    return dict(Name=n,WallTicks=1000,CpuTicks=10,AllocatedBytes=20,Gen0=0,Gen1=0,Gen2=0,
                WorkingSetBefore=100,WorkingSetAfter=120,ProcessPeakAfter=120)

class PilotTests(unittest.TestCase):
    def fixture(self):
        image=dict(sha256="a"*64,physical_bytes=100,representation="raw")
        order=schedule(2);keys=["a","b"];data={"a":b"a","b":b"bb"};stored={"a":1,"b":2}
        exp=dict(random=expected_reads(keys,data,stored,order),
                 sequential=expected_reads(keys,data,stored,[0,1]))
        names=["qualify_open","random_cache_disabled","sequential_one_group_cache"]
        row=dict(phase=PHASE,suite="sha256",lane="C0",mode="first",representation="raw",
            image_sha256=image["sha256"],physical_bytes=100,random_order=order,stopwatch_frequency=1000000000,
            stopwatch_high_resolution=True,pid=1,phases=[phase(n) for n in names],
            envelope=dict(phase("measured_envelope"),WallTicks=4000,CpuTicks=40,AllocatedBytes=80),
            random=dict(exp["random"],LatencyTicks=[1]*256),sequential=dict(exp["sequential"],LatencyTicks=[]),
            warm_random=None,warm_sequential=None)
        return row,image,order,exp

    def test_schedule(self):
        order=schedule(420)
        self.assertEqual(len(order),256)
        self.assertGreater(max(order),255)
        self.assertTrue(all(0<=i<420 for i in order))
    def test_balanced_pairs(self):
        rows=list(launch_order())
        self.assertEqual(len(rows),16)
        for mode in ("first","warmed"):
            for lane in ("C0","C1"):
                self.assertEqual(sorted(r[2] for r in rows if r[1]==mode and r[3]==lane),[0,0,1,1])
    def test_valid(self):
        row,image,order,exp=self.fixture()
        check_sample(row,"sha256","C0","first",image,order,exp)
    def test_drift(self):
        row,image,order,exp=self.fixture()
        for field in ("physical_bytes","random_order","image_sha256"):
            bad=copy.deepcopy(row);bad[field]=None
            with self.assertRaises(ValueError):check_sample(bad,"sha256","C0","first",image,order,exp)
    def test_counter_drift(self):
        row,image,order,exp=self.fixture();row["random"]["FetchedBytes"]+=1
        with self.assertRaises(ValueError):check_sample(row,"sha256","C0","first",image,order,exp)
    def test_warmup_and_envelope(self):
        row,image,order,exp=self.fixture()
        for field,value in (("warm_random",row["random"]),("envelope",phase("measured_envelope"))):
            bad=copy.deepcopy(row);bad[field]=value
            with self.assertRaises(ValueError):check_sample(bad,"sha256","C0","first",image,order,exp)
if __name__=="__main__":unittest.main()
