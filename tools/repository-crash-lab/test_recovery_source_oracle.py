import copy
import unittest

from recovery_source_oracle import CASES, MODES, scope_for, verify_outcome


class RecoverySourceOracleTests(unittest.TestCase):
    def row(self, mode):
        _, name=mode.split("-",1)
        count,present,cp,foreign,gap,issued,validated,refusal=CASES[name]
        return dict(checkpoint_sha256="digest", gap=gap, revision=0, authority="NONE",
                    issued=dict(issued=issued,error=refusal,state="pending" if issued else "closed",
                                lease_id="01"*32,ordinal=1,scope=scope_for(count,present)),
                    consumed=dict(validated=validated,error=None if validated else
                                  "foreign, reused or wrong-scope proposal",
                                  replay_denied=True,reissue_denied=True,state="closed",
                                  lease_id=("02" if gap else "01")*32,ordinal=2,
                                  authority="NONE",ack_status="UNKNOWN"))

    def test_inventory_and_mutations(self):
        self.assertEqual(len(MODES),16)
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
            with self.assertRaises(ValueError):
                verify_outcome(mode,row,"wrong digest")

    def test_gap_requires_new_lease(self):
        row=self.row("sha256-lease-gap")
        row["consumed"]["lease_id"]=row["issued"]["lease_id"]
        with self.assertRaises(ValueError):
            verify_outcome("sha256-lease-gap",row,"digest")
