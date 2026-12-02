import copy
import unittest

from anchor_install_cut_oracle import MODES, target
from reconciliation_process_oracle import ALL_MODES, expected_verdict, verify_observation
from integrated_crash_oracle import sha


class ReconciliationProcessOracleTests(unittest.TestCase):
    def make(self, mode):
        n = target(mode)
        post = mode not in MODES
        anchor = bytes(160) if post or n else None
        temp = None if post else bytes(160)
        images = dict(anchor=anchor, ledger=bytes(n*192), temp=temp)
        names = sorted(["intent.lab"] + (["anchor.lab"] if anchor is not None else []) +
                       ([f"anchor-{n}.tmp"] if temp is not None else []))
        row = dict(mode=mode, controller_exit=-9, worker_exit=0,
                   contention=["blocked", "acquired"], controller_fd=[1, 2],
                   worker_fd=[1, 2], directory_inode=[1, 2], worker_cloexec=True,
                   anchor_count=n if post else 0 if n else None, temp_count=None if post else n,
                   ledger_bytes=n*192, names=names, acknowledged=False,
                   reallocation_rejected=True, authority="NONE", outcome="pass")
        if post:
            row.update(installed_inode=[1, 3], temp_inode_before_install=[1, 3],
                       prior_inode=[1, 6] if n else None)
        files = {k: None if v is None else dict(bytes=len(v), sha256=sha(v), inode=[1, i+3])
                 for i, (k, v) in enumerate(images.items())}
        receipt = dict(pid=100, lease_fd=4, directory_inode=[1, 2], cloexec=True,
                       stable_twice=True, lease_closed=True, contention="blocked",
                       names=names, temp_name=None if post else f"anchor-{n}.tmp",
                       verdict=expected_verdict(mode), authority="NONE", files=files)
        return row, receipt, images

    def test_all_shapes(self):
        for mode in ALL_MODES:
            verify_observation(*self.make(mode))

    def test_wrong_receipt_fails_closed(self):
        for mode in ALL_MODES:
            row, receipt, images = self.make(mode)
            for field, value in (("stable_twice", False), ("lease_closed", False),
                                 ("cloexec", False), ("contention", "acquired"),
                                 ("directory_inode", [1, 99]), ("authority", "RECOVERY"),
                                 ("verdict", "ANCHORED"), ("names", []), ("pid", 0)):
                with self.subTest(mode=mode, field=field), self.assertRaises(ValueError):
                    verify_observation(row, dict(receipt, **{field:value}), images)
            bad = copy.deepcopy(receipt)
            bad["files"]["ledger"]["sha256"] = "0"*64
            with self.assertRaises(ValueError):
                verify_observation(row, bad, images)
            with self.assertRaises(ValueError):
                verify_observation(dict(row, acknowledged=True), receipt, images)

    def test_installed_inode_and_missing_image(self):
        row, receipt, images = self.make("advance-before-ack")
        receipt["files"]["anchor"]["inode"] = [1, 99]
        with self.assertRaises(ValueError):
            verify_observation(row, receipt, images)
        row, receipt, images = self.make("bootstrap-before-install")
        receipt["files"]["anchor"] = receipt["files"]["temp"]
        with self.assertRaises(ValueError):
            verify_observation(row, receipt, images)
