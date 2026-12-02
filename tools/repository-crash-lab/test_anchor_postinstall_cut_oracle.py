import unittest
import test_anchor_install_cut_oracle as preinstall
from anchor_install_cut_oracle import POST_MODES,STEPS,target,verify,verify_marker


class PostinstallTests(unittest.TestCase):
    def row(self,mode):
        n=target(mode)
        row=preinstall.AnchorInstallCutTests().row(mode)
        row.update(anchor_count=n,temp_count=None,names=["anchor.lab","intent.lab"],
                   installed_inode=[8,43],temp_inode_before_install=[8,43],
                   prior_inode=[8,44] if n else None)
        return row

    def marker(self,mode,data):
        n=target(mode)
        marker=preinstall.AnchorInstallCutTests().marker(mode,data)
        marker.update(cut="before-parent-flush",stage="FLUSH_PARENT",
                      completed=STEPS+["REPLACE_CURRENT" if n else "INSTALL_EXCLUSIVE"],
                      temp_inode_before_install=[8,43],prior_inode=[8,44] if n else None)
        return marker

    def test_locked_cases(self):
        for mode in POST_MODES:
            verify(self.row(mode))
            verify_marker(self.marker(mode,bytes(384)),mode,bytes(384))

    def test_reject_unsafe_images_and_identity(self):
        for mode in POST_MODES:
            for field,value in (("anchor_count",2),("temp_count",0),("names",["anchor.lab","intent.lab","anchor-0.tmp"]),
                                ("installed_inode",[8,45]),("temp_inode_before_install",[8,45]),
                                ("prior_inode",[8,43]),("ledger_bytes",384),("authority","TRUSTED"),
                                ("acknowledged",True),("worker_exit",-9),("worker_cloexec",False),
                                ("contention",["acquired"])):
                with self.subTest(mode=mode,field=field),self.assertRaises(ValueError):
                    verify(dict(self.row(mode),**{field:value}))

    def test_reject_wrong_boundary(self):
        data=bytes(384)
        for mode in POST_MODES:
            for field,value in (("cut","before-install"),("stage","VERIFY_CURRENT"),
                                ("completed",STEPS),("completed",STEPS+["FLUSH_PARENT"]),
                                ("temp_inode_before_install",[8,0]),("prior_inode",[8,43]),
                                ("acknowledged",True),("ledger_receipt",{}),("stopped",False)):
                with self.subTest(mode=mode,field=field),self.assertRaises(ValueError):
                    verify_marker(dict(self.marker(mode,data),**{field:value}),mode,data)
