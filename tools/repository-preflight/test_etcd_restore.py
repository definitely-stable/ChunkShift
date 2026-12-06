import hashlib
from pathlib import Path
import tempfile
import unittest
from dataclasses import replace

from durable_trust import Witness
from etcd_witness import Snapshot
from etcd_restore import (Observation, compare, check, snapshot_digest,
                          status_revision, historical_refusal, FUTURE, COMPACTED)
from intent_model import InvalidIntent


class RestoreTests(unittest.TestCase):
    def setUp(self):
        old = Witness("11"*32, 1, "22"*32)
        new = Witness("11"*32, 2, "33"*32)
        self.old = Snapshot("/chunkshift-lab/" + "ab"*16 + "/0/main", old, 2, 2, 1)
        self.new = replace(self.old, witness=new, revision=14, version=2)
        self.expected = Observation(7, 19, self.new)

    def test_exact_freshness(self):
        check(self.expected, self.expected)
        for cluster, revision, value, verdict in (
                (8, 13, self.old, (False, False, False, False)),
                (8, 1013, self.old, (False, True, False, False)),
                (7, 1013, self.old, (True, True, False, False)),
                (7, 19, replace(self.new, revision=13), (True, True, True, False)),
                (7, 19, replace(self.new, witness=replace(self.new.witness,
                       commitment="44"*32)), (True, True, False, False))):
            observed = Observation(cluster, revision, value)
            self.assertEqual(tuple(compare(self.expected, observed).values()), verdict)
            with self.assertRaises(InvalidIntent):
                check(self.expected, observed)
        with self.assertRaises(InvalidIntent):
            compare(self.expected, Observation(7, 19, replace(self.new, key=self.old.key[:-4]+"race")))

    def test_shape(self):
        for cluster, rev, snap in ((True,19,self.new), (0,19,self.new), (7,13,self.new),
                                   (7,19,replace(self.new,created=15)), (7,19,replace(self.new,version=0)), (7,19,replace(self.new,witness=None))):
            with self.assertRaises(InvalidIntent):
                Observation(cluster,rev,snap)

    def test_snapshot_checksum(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"snapshot.db"
            payload = b"x"*512
            raw = payload + hashlib.sha256(payload).digest()
            p.write_bytes(raw)
            self.assertEqual(snapshot_digest(p)["sha256"], hashlib.sha256(raw).hexdigest())
            for bad in (raw[:-1], raw[:-1]+bytes([raw[-1]^1]), payload):
                p.write_bytes(bad)
                with self.assertRaises(InvalidIntent):
                    snapshot_digest(p)

    def test_status_and_history(self):
        good = dict(hash=0,revision=13,totalKey=30,totalSize=512,version="3.6.0")
        status_revision(good,13)
        for bad in (dict(good,revision=14),dict(good,version=""),dict(good,hash=True),dict(good,extra=1)):
            with self.assertRaises(InvalidIntent):
                status_revision(bad,13)
        for expected in (FUTURE, COMPACTED):
            status, code, message = expected
            reply = dict(code=code,message=message)
            historical_refusal(status,reply,expected)
            for s,r in ((200,reply),(status,dict(reply,code=7)),(status,dict(reply,kvs=[]))):
                with self.assertRaises(InvalidIntent):
                    historical_refusal(s,r,expected)


if __name__ == "__main__":
    unittest.main()
