"""Fail-closed identity tests; timings and random raw PackIds are not fixed."""
import copy
import unittest
from calibration_replay_lock import canonical, identity, check_calibration, KINDS, SUITES, LANES, ORDERS, PHASE

class CalibrationLockTests(unittest.TestCase):
    def fixture(self):
        samples=[]
        base=[(k,s) for k in KINDS for s in SUITES]
        for b,order in enumerate(ORDERS):
            for kind,suite in base[b:]+base[:b]:
                for pos,i in enumerate(order):
                    lane=LANES[i]
                    row=dict(phase="A2_0_METROLOGY_ONLY",kind=kind,suite=suite,lane=lane,
                        fixture_sha256="a"*64,keys=["b"*64],random_order=[0],raw_bytes=100,
                        raw_sha256="c"*64,candidate_bytes=0,candidate_sha256=None,chosen="raw",
                        chosen_bytes=100,phases=[dict(Name="read",WallTicks=10)],
                        random=dict(Count=1,LogicalBytes=1,FetchedBytes=1,MaterializedRawBytes=1,
                                    OutputSha256="d"*64,LatencyTicks=[1]),
                        sequential=dict(Count=1,LogicalBytes=1,FetchedBytes=1,MaterializedRawBytes=1,
                                        OutputSha256="d"*64,LatencyTicks=[]))
                    samples.append(dict(block=b,kind=kind,suite=suite,position=pos,lane=lane,result=row))
        expected={f'{s["kind"]}-{s["suite"]}-{s["lane"]}':canonical(identity(s["result"])) for s in samples}
        lock=dict(phase=PHASE,head="e"*40,run=1,conditions=expected,canonical_sha256=canonical(expected))
        return samples,lock

    def test_exact(self):
        s,l=self.fixture()
        self.assertEqual(check_calibration(s,l)["canonical_sha256"],l["canonical_sha256"])

    def test_timings_and_raw_pack_id_not_locked(self):
        s,l=self.fixture()
        s[0]["result"]["phases"][0]["WallTicks"]=100
        s[0]["result"]["random"]["LatencyTicks"]=[99]
        s[0]["result"]["raw_sha256"]="f"*64
        s[0]["result"]["pid"]=999
        self.assertEqual(check_calibration(s,l)["conditions"],l["conditions"])

    def test_counter_drift(self):
        s,l=self.fixture()
        s[0]["result"]["random"]["FetchedBytes"]+=1
        with self.assertRaises(ValueError):check_calibration(s,l)

    def test_candidate_drift(self):
        s,l=self.fixture()
        s[0]["result"]["candidate_sha256"]="f"*64
        with self.assertRaises(ValueError):check_calibration(s,l)

    def test_phase_boundary_drift(self):
        s,l=self.fixture()
        s[0]["result"]["phases"][0]["Name"]="different"
        with self.assertRaises(ValueError):check_calibration(s,l)

    def test_request_order_drift(self):
        s,l=self.fixture()
        s[0]["result"]["random_order"]=[1]
        with self.assertRaises(ValueError):check_calibration(s,l)

    def test_missing_duplicate_or_reordered(self):
        s,l=self.fixture()
        for bad in (s[:-1],s[:-1]+[copy.deepcopy(s[0])],[s[1],s[0]]+s[2:]):
            with self.assertRaises(ValueError):check_calibration(bad,l)

    def test_tampered_lock(self):
        s,l=self.fixture()
        l["conditions"]["mixed-sha256-C0"]="f"*64
        with self.assertRaises(ValueError):check_calibration(s,l)

if __name__=="__main__":
    unittest.main()
