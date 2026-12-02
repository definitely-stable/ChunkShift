import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from lease_lifetime_cases import assert_no_children
from lease_lifetime_oracle import MODES,verify


class LeaseLifetimeOracleTests(unittest.TestCase):
    def row(self,mode):
        active=mode!="idle-eof"
        survivor="worker" if mode=="controller-first" else "controller" if active else None
        return dict(mode=mode,controller_pid=101,worker_pid=102,lease_fd=4,
                    contention=["blocked","blocked","acquired"] if active else ["blocked","acquired"],
                    controller_exit=-9,worker_exit=-9 if active else 0,
                    ledger_bytes=192 if active else 0,anchor_count=0,
                    controller_fd=[8,42],worker_fd=[8,42],directory_inode=[8,42],
                    worker_cloexec=True,worker_exclusive_flock=True,controller_exclusive_flock=True,
                    survivor=survivor,survivor_fd=[8,42] if active else None,
                    survivor_exclusive_flock=active,reallocation_rejected=True,authority="NONE",outcome="pass")

    def test_locked_cases(self):
        for mode in MODES:
            verify(self.row(mode))

    def test_reject_early_release_wrong_identity_or_ack(self):
        for mode in MODES:
            for field,value in (("contention",["acquired"]),("worker_exit",3),("worker_fd",[8,43]),
                                ("worker_exclusive_flock",False),("worker_cloexec",False),
                                ("controller_exclusive_flock",False),("controller_exit",0),
                                ("authority","TRUSTED"),("ledger_bytes",384),("anchor_count",1),
                                ("reallocation_rejected",False)):
                with self.subTest(mode=mode,field=field),self.assertRaises(ValueError):
                    verify(dict(self.row(mode),**{field:value}))

    def test_survivor_must_own_same_lock(self):
        for mode in MODES[:2]:
            for field,value in (("survivor",None),("survivor_fd",[8,43]),("survivor_exclusive_flock",False)):
                with self.assertRaises(ValueError):
                    verify(dict(self.row(mode),**{field:value}))

    def test_isolated_supervisor_rejects_live_child(self):
        with tempfile.TemporaryDirectory() as directory:
            evidence=Path(directory)
            assert_no_children(evidence,"empty")
            self.assertEqual(json.loads((evidence/"empty-children.json").read_text()),
                             dict(no_children=True,children=[]))
            # A harmless real child blocks on stdin until our cleanup. The
            # supervisor must refuse acceptance, not signal or ignore it.
            with subprocess.Popen([sys.executable,"-c","import sys; sys.stdin.read()"],
                                  stdin=subprocess.PIPE) as child:
                try:
                    with self.assertRaisesRegex(ValueError,"unexpected adopted child"):
                        assert_no_children(evidence,"live")
                    report=json.loads((evidence/"live-children.json").read_text())
                    self.assertFalse(report["no_children"])
                    self.assertEqual(report["waitpid"],0)
                    self.assertIn(child.pid,[item["pid"] for item in report["children"]])
                    self.assertIsNone(child.poll())
                finally:
                    child.communicate(timeout=10)
            assert_no_children(evidence,"reaped")
