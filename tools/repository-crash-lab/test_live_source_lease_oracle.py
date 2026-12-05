"""Negative controls for the new independent outcome oracle."""
import copy
import unittest
from pathlib import Path
from types import SimpleNamespace
from live_source_lease_oracle import CASES, MODES, canonical, scope_for, verify_outcome, verify_provider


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

    def test_provider_transcript_negative_controls(self):
        # A fixed structural fixture for the transcript checker; real frame
        # construction and native I/O belong to the hosted physical matrix.
        mode="sha256-abort-review"
        identity=SimpleNamespace(repository=bytes.fromhex("cd"*32),
                                 ledger=bytes.fromhex("ab"*32))
        binding=SimpleNamespace(transaction="01"*32,pack="02"*32,
                                digest="03"*32,length=65850)
        history=bytes(192)
        newer=history+bytes(192)
        epoch="a1"*32
        row=self.row(mode)
        row.update(pid=100,lease_fd=3)
        source=[dict(kind="start",ready=dict(ready=True,pid=200,epoch=epoch,generation=1),
                     parent=100,repository=identity.repository.hex(),
                     ledger=identity.ledger.hex(),binding=binding.__dict__,
                     suite=2,history=history.hex(),fd_inventory={"4":"socket:[1]"})]
        calls=[]
        for n in range(1,4):
            challenge=f"{n:064x}"
            request=canonical(dict(op="read",challenge=challenge))
            response=canonical(dict(epoch=epoch,generation=1,challenge=challenge,
                checkpoint=dict(repository=identity.repository.hex(),
                    ledger=identity.ledger.hex(),binding=binding.__dict__,suite=2,
                    count=1,tip=history[-32:].hex())))
            calls.append(dict(request=request,response=response,error=None,fd=4,
                              epoch=epoch,injected=False))
            source.append(dict(kind="read",request=request,response=response))
        source.extend([dict(kind="control",request=canonical({"op":"stop"}),
                            response=canonical({"stopped":True})),
                       dict(kind="exit",exitcode=0)])
        row["provider"]=dict(calls=calls,sources=[source])
        def check(value):
            return verify_provider(mode,value,history,newer,binding,identity,2,Path("/fixture"))
        self.assertEqual(check(row),[200])
        for mutation in ("reply", "challenge", "fd", "injected", "epoch", "source",
                         "exit", "inherited", "history"):
            bad=copy.deepcopy(row)
            call=bad["provider"]["calls"][1]
            events=bad["provider"]["sources"][0]
            if mutation=="reply":
                call["response"]="{}"
            elif mutation=="challenge":
                call["request"]=bad["provider"]["calls"][0]["request"]
            elif mutation=="fd":
                call["fd"]=3
            elif mutation=="injected":
                call["injected"]=True
            elif mutation=="epoch":
                call["epoch"]="ef"*32
            elif mutation=="source":
                events.pop(1)
            elif mutation=="exit":
                events[-1]["exitcode"]=1
            elif mutation=="inherited":
                events[0]["fd_inventory"]["8"]="/fixture/pack.lab"
            elif mutation=="history":
                events[0]["history"]=newer.hex()
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                check(bad)
