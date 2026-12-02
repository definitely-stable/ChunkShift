"""Fail-closed tests for the physical replay lock, without source downloads."""
import copy
import unittest
from physical_replay_lock import canonical, normalize, check_replay

class ReplayLockTests(unittest.TestCase):
    def fixture(self):
        reports=[dict(family="fixture",suite="sha256",pack=i,rows=[dict(chosen="raw",chosen_bytes=10)],
                      image_sha256={"source.raw":"1"*64,"C1-source.cslab2":"2"*64},images=2) for i in range(16)]
        plans={f"fixture-sha256-p{i}":dict(Frames=[dict(Key=str(i),Length=10,Live=True)]) for i in range(16)}
        expected={f"fixture-sha256-p{i}":canonical(normalize(r,plans[f"fixture-sha256-p{i}"]))
                  for i,r in enumerate(reports)}
        lock=dict(phase="A1E1B_PHYSICAL_REPLAY_LOCK_V1",head="a"*40,run=1,
                  reports=expected,canonical_sha256=canonical(expected))
        return reports,plans,lock
    def test_exact(self):
        r,p,l=self.fixture()
        self.assertEqual(check_replay(r,p,l)["canonical_sha256"],l["canonical_sha256"])
    def test_raw_pack_id_randomization(self):
        r,p,l=self.fixture()
        r[0]["image_sha256"]["source.raw"]="3"*64
        self.assertEqual(check_replay(r,p,l)["reports"],l["reports"])
    def test_compressed_drift(self):
        r,p,l=self.fixture();r[0]["image_sha256"]["C1-source.cslab2"]="3"*64
        with self.assertRaises(ValueError):check_replay(r,p,l)
    def test_decision_drift(self):
        r,p,l=self.fixture();r[0]["rows"][0]["chosen_bytes"]+=1
        with self.assertRaises(ValueError):check_replay(r,p,l)
    def test_plan_drift(self):
        r,p,l=self.fixture();p["fixture-sha256-p0"]["Frames"][0]["Live"]=False
        with self.assertRaises(ValueError):check_replay(r,p,l)
    def test_missing_and_duplicate(self):
        r,p,l=self.fixture()
        for bad in (r[:-1],r[:-1]+[copy.deepcopy(r[0])]):
            with self.assertRaises(ValueError):check_replay(bad,p,l)
    def test_raw_inventory_drift(self):
        r,p,l=self.fixture();r[0]["image_sha256"]["different.raw"]=r[0]["image_sha256"].pop("source.raw")
        with self.assertRaises(ValueError):check_replay(r,p,l)
    def test_tampered_lock(self):
        r,p,l=self.fixture();l["reports"]["fixture-sha256-p0"]="f"*64
        with self.assertRaises(ValueError):check_replay(r,p,l)

if __name__=="__main__":
    unittest.main()
