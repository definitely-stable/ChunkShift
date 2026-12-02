import json
import unittest

from reconciliation_negative_oracle import ERRORS, MODES, VERDICTS, verify


class NegativeOracleTests(unittest.TestCase):
    def fixture(self):
        return dict(directory={"inode":[1,2]}, members={})

    def test_exact_refusals(self):
        before = self.fixture()
        for mode, error in ERRORS.items():
            stderr = "Traceback (most recent call last):\n  fixture\n"+error+"\n"
            self.assertIsNone(verify(mode, 1, "", stderr, before, before, emitted={}))
            for code, out, err, files in ((0,"",stderr,{}), (1,"{}",stderr,{}),
                    (1,"","wrong error",{}), (1,"",stderr,{"anchor":"bad"})):
                with self.subTest(mode=mode, code=code, out=out), self.assertRaises(ValueError):
                    verify(mode, code, out, err, before, before, emitted=files)

    def test_no_mutation(self):
        before = self.fixture()
        for mode in MODES:
            with self.assertRaises(ValueError):
                verify(mode, 1, "", "", before, {}, emitted={})

    def test_verdict_and_receipt(self):
        before = self.fixture()
        for mode, verdict in VERDICTS.items():
            receipt = dict(verdict=verdict, authority="NONE", stable_twice=True,
                           lease_closed=True, cloexec=True, contention="blocked", pid=42,
                           lease_fd=3, directory_inode=[1,2], names=[], temp_name=None,
                           files=dict(anchor=None,ledger=None,temp=None))
            self.assertEqual(verify(mode,0,json.dumps(receipt),"",before,before,emitted={}),receipt)
            for field,value in (("authority","RECOVERY"),("verdict","ANCHORED"),
                    ("stable_twice",False),("lease_closed",False),("cloexec",False),
                    ("contention","acquired"),("directory_inode",[1,3]),("names",["unknown"]),
                    ("pid",0),("lease_fd",2)):
                with self.subTest(mode=mode,field=field), self.assertRaises(ValueError):
                    verify(mode,0,json.dumps(dict(receipt,**{field:value})),"",before,before,emitted={})
