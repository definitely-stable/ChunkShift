import copy
import unittest
from compression_a2_4b import expected_stages,validate_profile,launch_order

class ProfileTests(unittest.TestCase):
    def fixture(self):
        report=dict(images={"C1":{"representation":"compressed","physical_bytes":518}},
                    stored_frames=[dict(raw_bytes=200,stored_bytes=50,encoding=1),
                                   dict(raw_bytes=300,stored_bytes=300,encoding=0)],
                    random_order=[0,1,0])
        names=("qualify_open","random_cache_disabled","sequential_one_group_cache")
        row=dict(phases=[dict(Name=n,WallTicks=1000) for n in names],random=dict(LatencyTicks=[100,100,100]),
                 timer_pair_ticks=[1]*64,profile_phases={n:[
                    dict(Name=k,Calls=c,Bytes=b,Ticks=5) for k,(c,b) in expected_stages(report,n).items()]
                    for n in names})
        return row,report

    def test_exact(self):
        r,p=self.fixture()
        a=validate_profile(r,p)
        self.assertEqual(a["random_cache_disabled"]["denominator_ticks"],300)
        self.assertEqual(expected_stages(p,"random_cache_disabled")["ZstdDecode"],(2,400))
        self.assertEqual(expected_stages(p,"qualify_open")["PayloadRead"],(2,350))

    def test_raw_control(self):
        _,p=self.fixture();p["images"]["C1"]["representation"]="raw"
        self.assertEqual(expected_stages(p,"random_cache_disabled"),{})
        self.assertEqual(set(expected_stages(p,"qualify_open")),{"ImageSha","RawVerify","Inventory"})

    def test_call_byte_drift(self):
        r,p=self.fixture()
        for field in ("Calls","Bytes"):
            bad=copy.deepcopy(r);bad["profile_phases"]["random_cache_disabled"][0][field]+=1
            with self.assertRaises(ValueError):validate_profile(bad,p)

    def test_overlap_or_negative(self):
        r,p=self.fixture()
        for ticks in (301,-1):
            bad=copy.deepcopy(r);bad["profile_phases"]["random_cache_disabled"][0]["Ticks"]=ticks
            with self.assertRaises(ValueError):validate_profile(bad,p)

    def test_missing_duplicate_stage(self):
        r,p=self.fixture()
        for replace in (False,True):
            bad=copy.deepcopy(r);a=bad["profile_phases"]["qualify_open"];a.pop()
            if replace:a.append(copy.deepcopy(a[0]))
            with self.assertRaises(ValueError):validate_profile(bad,p)

    def test_calibration(self):
        r,p=self.fixture();r["timer_pair_ticks"].pop()
        with self.assertRaises(ValueError):validate_profile(r,p)

    def test_balanced_pairs(self):
        rows=list(launch_order());self.assertEqual(len(rows),16)
        for mode in ("first","warmed"):
            for v in ("B1","P1"):
                self.assertEqual(sorted(r[2] for r in rows if r[1]==mode and r[3]==v),[0,0,1,1])

if __name__=="__main__":unittest.main()
