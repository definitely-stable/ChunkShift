import os
import json
from pathlib import Path
import tempfile
import unittest
from etcd_rejoin import inventory, rejoined, restart_marker


def states():
    endpoints = [f"https://127.0.0.1:{i + 1234}" for i in range(3)]
    original = [dict(endpoint=e, cluster=9, member=101+i, leader=101, term=2,
                     revision=13, committed=40, applied=40) for i,e in enumerate(endpoints)]
    survivors = [dict(r, leader=102, term=3, revision=19, committed=47, applied=47)
                 for r in original[1:]]
    current = [dict(r, leader=102, term=3, revision=19, committed=48, applied=48) for r in original]
    return original, survivors, current, endpoints[0]


class RejoinTests(unittest.TestCase):
    def test_exact_membership_and_barrier(self):
        args = states()
        self.assertEqual(rejoined(*args, before_revision=13, revision=19),
                         dict(member=101, leader=102, term=3, barrier=47, applied=48, revision=19))
        for change in (dict(member=104), dict(cluster=10), dict(leader=101), dict(term=2),
                       dict(revision=18), dict(applied=46), dict(applied=True), dict(committed=39),
                       dict(endpoint="foreign")):
            old, live, now, removed = states()
            now[0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                rejoined(old, live, now, removed, before_revision=13, revision=19)
        old, live, now, removed = states()
        for replacement in (now[1:], [now[1], now[1], now[2]]):
            with self.assertRaises(ValueError):
                rejoined(old, live, replacement, removed, before_revision=13, revision=19)
        old, live, now, removed = states()
        for r in now:
            r["leader"] = 103
        with self.assertRaises(ValueError):
            rejoined(old, live, now, removed, before_revision=13, revision=19)

    @unittest.skipUnless(os.name == "posix" and hasattr(os, "O_NOFOLLOW"), "POSIX data inventory")
    def test_retained_data_identity_and_hashes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "voter"
            (root / "member/wal").mkdir(parents=True)
            (root / "member/snap").mkdir()
            db = root / "member/snap/db"
            wal = root / "member/wal/0000000000000000-0000000000000000.wal"
            db.write_bytes(b"backend"); wal.write_bytes(b"wal")
            first = inventory(root)
            self.assertEqual(inventory(root), first)
            replacement = root / "member/snap/replacement"
            replacement.write_bytes(b"backend")
            replacement.replace(db)
            self.assertNotEqual(inventory(root), first)
            db.write_bytes(b"changed")
            self.assertNotEqual(inventory(root), first)
            wal.unlink()
            with self.assertRaises(ValueError):
                inventory(root)
            wal.symlink_to(db)
            with self.assertRaises(ValueError):
                inventory(root)


    def test_exact_restart_log(self):
        old = states()[0][0]
        start = {"msg":"starting an etcd server", "member-initialized":True,
                 "force-new-cluster":False, "initial-cluster-state":"existing",
                 "data-dir":"/lab/witness-0", "etcd-version":"3.6.17"}
        resume = {"msg":"restarting local member", "local-member-id":"65",
                  "cluster-id":"9", "commit-index":40}
        def verify(rows):
            return restart_marker(b"\n".join(json.dumps(r).encode() for r in rows), old,
                                  "/lab/witness-0", "3.6.17")
        self.assertEqual(verify([start, resume]), dict(member=101, cluster=9, commit_index=40))
        for rows in ([resume,start], [start,dict(resume,msg="starting local member")],
                     [start,dict(resume,**{"local-member-id":"66"})],
                     [start,dict(resume,**{"commit-index":39})],
                     [start,dict(resume,**{"commit-index":True})],
                     [dict(start,**{"force-new-cluster":True}),resume],
                     [dict(start,**{"initial-cluster-state":"new"}),resume],
                     [start,resume,dict(msg="fatal",level="fatal")]):
            with self.assertRaises(ValueError):
                verify(rows)


if __name__ == "__main__":
    unittest.main()
