"""Negative controls for the new independent outcome oracle."""
import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from live_source_lease_oracle import (CASES, MODES, canonical, scope_for,
    verify_outcome, verify_provider, verify_child_receipts)
from lease_lifetime_cases import assert_no_children, assert_only_owned_child
from live_source_lease_host import LeaseHost
from private_anchor_io import Identity
from intent_model import Binding, Kind, Record, InvalidIntent
from intent_framing import encode_history
from checkpoint_provider import parse, wire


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

    def test_exact_owned_child_and_unknown_live_or_exited_child(self):
        # Real child lifetimes on the same hosted Linux OS, no timing-based
        # sleep assumptions. An exited child remains waitable via WNOWAIT.
        with tempfile.TemporaryDirectory() as d:
            evidence=Path(d)
            with subprocess.Popen([sys.executable,"-c","import sys; sys.stdin.read()"],
                                  stdin=subprocess.PIPE,close_fds=True) as host:
                try:
                    assert_only_owned_child(evidence,"exact",host)
                    with subprocess.Popen([sys.executable,"-c","import sys; sys.stdin.read()"],
                                          stdin=subprocess.PIPE,close_fds=True) as extra:
                        try:
                            with self.assertRaises(ValueError):
                                assert_only_owned_child(evidence,"extra-live",host)
                        finally:
                            extra.stdin.close()
                            extra.wait(timeout=10)
                    with subprocess.Popen([sys.executable,"-c","pass"],close_fds=True) as zombie:
                        os.waitid(os.P_PID,zombie.pid,os.WEXITED|os.WNOWAIT)
                        with self.assertRaises(ValueError):
                            assert_only_owned_child(evidence,"extra-exited",host)
                        # The check must not reap the unexpected exit.
                        self.assertEqual(os.waitid(os.P_PID,zombie.pid,
                            os.WEXITED|os.WNOWAIT).si_pid,zombie.pid)
                        zombie.wait(timeout=10)
                    assert_only_owned_child(evidence,"exact-again",host)
                    # Original guard has NOT been relaxed.
                    with self.assertRaises(ValueError):
                        assert_no_children(evidence,"original-rejects")
                finally:
                    host.stdin.close()
                    host.wait(timeout=10)
                with self.assertRaises(ValueError):
                    assert_only_owned_child(evidence,"dead-provider",host)
            assert_no_children(evidence,"final-empty")

    def test_child_receipt_mutations(self):
        with tempfile.TemporaryDirectory() as d:
            evidence=Path(d)
            row={"pid":100}
            label="case"
            good=dict(no_children=False,expected_provider=200,before=[200],after=[200],
                      exited=None,provider={"Name":"python","State":"S (sleeping)",
                                           "PPid":"100","Tgid":"200"},parent=100)
            empty=dict(no_children=True,children=[])
            def write(phase,v):
                (evidence/(label+"-"+phase+"-children.json")).write_text(json.dumps(v))
            for phase in ("first","second"):
                write(phase+"-after-verifier",good)
            write("after-provider",empty)
            verify_child_receipts("sha256-reconcile-review",row,evidence,label,[200])
            for field,value in (("before",[200,201]),("after",[]),("exited",201),
                                ("expected_provider",201),("parent",101)):
                bad=copy.deepcopy(good)
                bad[field]=value
                write("second-after-verifier",bad)
                with self.subTest(field=field), self.assertRaises(ValueError):
                    verify_child_receipts("sha256-reconcile-review",row,evidence,label,[200])
            write("second-after-verifier",good)
            write("after-provider",good)
            with self.assertRaises(ValueError):
                verify_child_receipts("sha256-reconcile-review",row,evidence,label,[200])
            for phase in ("first","second"):
                write(phase+"-after-verifier",empty)
            write("after-provider",empty)
            verify_child_receipts("sha256-stop-issue",row,evidence,label,[200])
            write("first-after-verifier",good)
            with self.assertRaises(ValueError):
                verify_child_receipts("sha256-stop-issue",row,evidence,label,[200])


    def test_stopped_source_distinct_from_transport_failure(self):
        # Real independently provisioned process. The transport-failure
        # negative control fails before sending, so no outstanding response
        # contaminates the subsequent real exchange/stop.
        identity=Identity(bytes.fromhex("cd"*32),bytes.fromhex("ab"*32))
        binding=Binding("01"*32,"02"*32,"03"*32,65850)
        history,_=encode_history(identity.ledger,(Record(Kind.INTENT,binding),))
        request=wire(dict(op="read",challenge="a1"*32))
        with tempfile.TemporaryDirectory() as d:
            evidence=Path(d)
            namespace=evidence/"namespace"
            namespace.mkdir()
            with LeaseHost(identity,binding,2,history,namespace) as host:
                channel=Mock()
                channel.send_bytes.side_effect=OSError("injected send failure")
                with self.assertRaisesRegex(InvalidIntent,"^host transport failure$"):
                    host._exchange(channel,request,"read")
                self.assertEqual(host.events[-1],dict(kind="read",
                    request=request.decode("ascii"),response=None,error="transport failure"))
                self.assertEqual(parse(host.read(request))["generation"],1)
                host.stop()
                self.assertIsNone(host.read_fd)
                self.assertIsNone(host.active_child)
                # The closed-source path must not invoke send or receive.
                channel.reset_mock()
                with self.assertRaisesRegex(InvalidIntent,"^host unavailable$"):
                    host._exchange(channel,request,"read")
                channel.send_bytes.assert_not_called()
                channel.poll.assert_not_called()
                channel.recv_bytes.assert_not_called()
                self.assertEqual(host.events[-1],dict(kind="read",
                    request=request.decode("ascii"),response=None,error="host unavailable"))
                with self.assertRaisesRegex(InvalidIntent,"^host unavailable$"):
                    host.read(request)
                self.assertEqual(host.events[-1],dict(kind="read",
                    request=request.decode("ascii"),response=None,error="host unavailable"))
            assert_no_children(evidence,"provider-stopped")
