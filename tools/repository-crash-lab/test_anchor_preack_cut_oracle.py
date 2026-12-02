import unittest
import test_anchor_postinstall_cut_oracle as postinstall
from anchor_install_cut_oracle import ACK_MODES,FLUSHED_STEPS,STEPS,target,verify,verify_marker


class PreAckTests(unittest.TestCase):
    def row(self,mode):
        return postinstall.PostinstallTests().row(mode)

    def marker(self,mode,data):
        n=target(mode)
        marker=postinstall.PostinstallTests().marker(mode,data)
        marker.update(cut="before-ack",stage="RETURN_ACK",
                      completed=STEPS+["REPLACE_CURRENT" if n else "INSTALL_EXCLUSIVE"]+FLUSHED_STEPS,
                      operation_parent_closed=True,prior_history_count=n,target_model_ack=False)
        return marker

    def test_locked_cases(self):
        for mode in ACK_MODES:
            verify(self.row(mode))
            verify_marker(self.marker(mode,bytes(384)),mode,bytes(384))

    def test_reject_incomplete_or_acknowledged_boundary(self):
        data=bytes(384)
        for mode in ACK_MODES:
            marker=self.marker(mode,data)
            for field,value in (("cut","before-parent-flush"),("stage","FLUSH_PARENT"),
                                ("completed",marker["completed"][:-1]),
                                ("completed",[s for s in marker["completed"] if s!="FLUSH_PARENT"]),
                                ("completed",marker["completed"]+["RETURN_ACK"]),
                                ("completed",marker["completed"][:-2]+list(reversed(marker["completed"][-2:]))),
                                ("operation_parent_closed",False),("prior_history_count",2),
                                ("target_model_ack",True),("acknowledged",True),
                                ("prior_count",2),("stopped",False),("ledger_receipt",{})):
                with self.subTest(mode=mode,field=field),self.assertRaises(ValueError):
                    verify_marker(dict(marker,**{field:value}),mode,data)

    def test_reject_unsafe_images_and_authority(self):
        for mode in ACK_MODES:
            for field,value in (("anchor_count",2),("temp_count",0),("names",[]),
                                ("installed_inode",[8,45]),("prior_inode",[8,43]),
                                ("ledger_bytes",384),("authority","TRUSTED"),
                                ("acknowledged",True),("worker_exit",-9),("worker_cloexec",False),
                                ("contention",["acquired"]),("reallocation_rejected",False)):
                with self.subTest(mode=mode,field=field),self.assertRaises(ValueError):
                    verify(dict(self.row(mode),**{field:value}))
