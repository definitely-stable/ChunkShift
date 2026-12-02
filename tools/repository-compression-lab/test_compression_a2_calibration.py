"""Fail-closed unit tests of the calibration ledger and balanced launch order."""
import copy
import unittest
from compression_a2_calibration import plan_order, validate_measurement, nearest_rank, LANES

def phase(name,wall=1000):
    return dict(Name=name,WallTicks=wall,CpuTicks=10,AllocatedBytes=20,Gen0=0,Gen1=0,Gen2=0,
                WorkingSetBefore=100,WorkingSetAfter=120,ProcessPeakAfter=120)

class CalibrationTests(unittest.TestCase):
    def row(self):
        names=["raw_build","raw_verify","random_cache_disabled","sequential_one_group_cache"]
        return dict(stopwatch_frequency=1000000000,stopwatch_high_resolution=True,pid=1,
            phases=[phase(n) for n in names],envelope=dict(phase("measured_envelope",5000),CpuTicks=50,AllocatedBytes=100),
            overhead=[phase("empty",0) for _ in range(16)],
            random=dict(LatencyTicks=[1]*256),sequential=dict(LatencyTicks=[]))

    def test_order(self):
        rows=list(plan_order())
        self.assertEqual(len(rows),64)
        for k in ("mixed","incompressible"):
            for s in ("sha256","blake3"):
                g=[r for r in rows if r[1:3]==(k,s)]
                self.assertEqual(len(g),16)
                for pos in range(4):
                    self.assertEqual({r[4] for r in g if r[3]==pos},set(LANES))
                pairs=[]
                for block in range(4):
                    lanes=[r[4] for r in g if r[0]==block]
                    pairs.extend(zip(lanes,lanes[1:]))
                self.assertEqual(len(set(pairs)),12)

    def test_valid(self):
        validate_measurement(self.row(),"C0")

    def test_missing_phase(self):
        r=self.row();r["phases"].pop(0)
        with self.assertRaises(ValueError):validate_measurement(r,"C0")

    def test_negative_counter(self):
        r=self.row();r["phases"][0]["AllocatedBytes"]=-1
        with self.assertRaises(ValueError):validate_measurement(r,"C0")

    def test_impossible_envelope(self):
        r=self.row();r["envelope"]["CpuTicks"]=1
        with self.assertRaises(ValueError):validate_measurement(r,"C0")

    def test_bad_latency_vector(self):
        r=self.row();r["random"]["LatencyTicks"]=[100]*256
        with self.assertRaises(ValueError):validate_measurement(r,"C0")

    def test_quantiles(self):
        self.assertEqual(nearest_rank(list(range(1,101)),.95),95)
        self.assertEqual(nearest_rank([2,4,8,16],.5),4)
        self.assertEqual(nearest_rank([2,4,8,16],.99),16)

if __name__=="__main__":unittest.main()
