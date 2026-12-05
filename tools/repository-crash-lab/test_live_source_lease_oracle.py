"""Negative controls for the new independent outcome oracle."""
import copy
import unittest
from live_source_lease_oracle import CASES, MODES, scope_for, verify_outcome


class LiveSourceLeaseOracleTests(unittest.TestCase):
    def row(self, mode):
        _, name = mode.split("-",1)
        count,present,cp,issued,valid,attempts,error = CASES[name]
        gap = name == "lease-gap"
        return dict(scenario=name, history_sha256="digest", gap=gap, revision=0,
                    authority="NONE", provider=dict(calls=[{} for _ in range(attempts)]),
                    issued=dict(issued=issued,error=None if issued else error,
                                state="pending" if issued else "closed",lease_id="01"*32,
                                ordinal=1,scope=scope_for(count,present)),
                    consumed=dict(validated=valid,error=error if issued else
                                  "foreign or reused provider proposal",
                                  replay_denied=True,reissue_denied=True,state="closed",
                                  lease_id=("02" if gap else "01")*32,ordinal=2,
                                  authority="NONE",ack_status="UNKNOWN"))

    def test_inventory_and_mutations(self):
        self.assertEqual(len(MODES),24)
        self.assertEqual(sum(CASES[n][3] for n in CASES),10)
        self.assertEqual(sum(CASES[n][4] for n in CASES),3)
        self.assertEqual(sum(CASES[n][5] for n in CASES),26)
        for mode in MODES:
            row=self.row(mode)
            verify_outcome(mode,row,"digest")
            for field,value in (("authority","ADOPT"),("ack_status","RETURNED"),
                                ("replay_denied",False),("reissue_denied",False),
                                ("validated",not row["consumed"]["validated"])):
                mutant=copy.deepcopy(row)
                mutant["consumed"][field]=value
                with self.subTest(mode=mode,field=field), self.assertRaises(ValueError):
                    verify_outcome(mode,mutant,"digest")
            mutant=copy.deepcopy(row)
            mutant["provider"]["calls"].pop()
            with self.assertRaises(ValueError):
                verify_outcome(mode,mutant,"digest")
            with self.assertRaises(ValueError):
                verify_outcome(mode,row,"wrong digest")

    def test_gap_requires_new_lease(self):
        row=self.row("sha256-lease-gap")
        row["consumed"]["lease_id"]=row["issued"]["lease_id"]
        with self.assertRaises(ValueError):
            verify_outcome("sha256-lease-gap",row,"digest")
