import unittest
from hashlib import sha256
from anchor_install_cut_oracle import MODES,STEPS,target,verify,verify_marker


class AnchorInstallCutTests(unittest.TestCase):
    def row(self,mode):
        n=target(mode)
        return dict(mode=mode,controller_exit=-9,worker_exit=0,
                    contention=["blocked","acquired"],controller_fd=[8,42],
                    worker_fd=[8,42],directory_inode=[8,42],worker_cloexec=True,
                    anchor_count=0 if n else None,temp_count=n,ledger_bytes=192*n,
                    names=sorted(["intent.lab",f"anchor-{n}.tmp"]+(["anchor.lab"] if n else [])),
                    acknowledged=False,reallocation_rejected=True,authority="NONE",outcome="pass")

    def marker(self,mode,data):
        n=target(mode)
        return dict(mode=mode,controller_pid=101,worker_pid=102,lease_fd=4,
                    cut="before-install",target=n,stage="REPLACE_CURRENT" if n else "INSTALL_EXCLUSIVE",
                    completed=list(STEPS),prior_count=n-1,acknowledged=False,stopped=True,
                    ledger_receipt=dict(command="append-1" if n else "create",pid=102,
                        count=n,state="Observed",observed_bytes=n*192,owned=True,
                        writer_closed=True,reader_closed=True,parent_closed=True,
                        sha256=sha256(data[:n*192]).hexdigest()))

    def test_locked_cases(self):
        for mode in MODES:
            verify(self.row(mode))
            verify_marker(self.marker(mode,bytes(384)),mode,bytes(384))

    def test_reject_unsafe_observations(self):
        for mode in MODES:
            for field,value in (("controller_exit",0),("worker_exit",-9),("contention",["acquired"]),
                                ("worker_fd",[8,43]),("worker_cloexec",False),("anchor_count",1),
                                ("temp_count",2),("ledger_bytes",384),("names",[]),
                                ("acknowledged",True),("reallocation_rejected",False),("authority","TRUSTED")):
                with self.subTest(mode=mode,field=field),self.assertRaises(ValueError):
                    verify(dict(self.row(mode),**{field:value}))

    def test_reject_wrong_cut_or_ack(self):
        data=bytes(384)
        for mode in MODES:
            for field,value in (("cut","after-install"),("completed",STEPS[:-1]),
                                ("prior_count",2),("acknowledged",True),("stopped",False),
                                ("ledger_receipt",{}),("worker_pid",101)):
                with self.subTest(mode=mode,field=field),self.assertRaises(ValueError):
                    verify_marker(dict(self.marker(mode,data),**{field:value}),mode,data)
