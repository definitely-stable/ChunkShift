import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from dataclasses import replace

from durable_trust import Witness
from etcd_witness import Snapshot
from etcd_restore import (Observation, compare, check, snapshot_digest,
                          status_revision, historical_refusal, FUTURE, COMPACTED, restore_log, corrupt_checksum_refusal)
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


    def test_pinned_console_restore_markers(self):
        path = Path("/lab/saved-snapshot.db")
        target = Path("/lab/plain/witness-0")
        fields = dict(path=str(path), **{"data-dir":str(target),
            "wal-dir":str(target/"member"/"wal"), "snap-dir":str(target/"member"/"snap")})
        def line(msg, details, caller="snapshot/v3_snapshot.go:305"):
            return ("2026-12-06T16:48:40Z\tinfo\t"+caller+"\t"+msg+"\t"+
                    json.dumps(details)+"\n").encode()
        begin = line("restoring snapshot", fields)
        end = line("restored snapshot", fields, "snapshot/v3_snapshot.go:333")
        bbolt = b"2026-12-06T16:48:40Z\tinfo\tbbolt\tbackend/backend.go:203\tOpening db with options: {NoSync: false}\n"
        trim = b"2026-12-06T16:48:40Z\tinfo\tschema/membership.go:138\tTrimming membership information from the backend...\n"
        bump = line("bumping latest revision", {"latest-revision":13,"bump-amount":1000,"new-latest-revision":1013})
        compact = line("marking revision compacted", {"revision":1013})
        self.assertEqual(len(restore_log(begin+bbolt+trim+end,path,target,13,False)),2)
        self.assertEqual(len(restore_log(begin+bbolt+bump+compact+end,path,target,13,True)),4)
        for raw, bumped in ((begin,False),(begin+end+end,False),(end+begin,False),
                             (begin+bump+compact+end,False),(begin+compact+bump+end,True),
                             (begin+bump+end,True),(begin+bump+line("marking revision compacted",{"revision":1012})+end,True),
                             (begin+line("restored snapshot",dict(fields,path="/foreign")),False),
                             (begin+line("restored snapshot",fields,"foreign.go:1"),False),
                             (begin+b'not a console record\n'+end,False),
                             (begin+b'2026-12-06T16:48:40Z\tfatal\tother.go:1\tfailure\n'+end,False),
                             (begin+end.replace(b'"path":',b'"path":"/duplicate","path":'),False)):
            with self.subTest(raw=raw, bump=bumped), self.assertRaises(InvalidIntent):
                restore_log(raw,path,target,13,bumped)


    def test_exact_corrupt_checksum_refusal(self):
        payload = bytes(range(32))
        trailer = payload[:-1] + bytes([payload[-1]^1])
        def output(a,b):
            return ("Error: expected sha256 ["+" ".join(map(str,a))+"], got ["+
                    " ".join(map(str,b))+"]\n").encode()
        raw = output(trailer,payload)
        corrupt_checksum_refusal(raw,payload.hex())
        for bad in (raw+raw, raw+b"unrelated failure\n", output(payload,payload),
                    output(trailer,payload[::-1]),output(trailer[:-1],payload),b"Error: checksum mismatch\n"):
            with self.assertRaises(InvalidIntent):
                corrupt_checksum_refusal(bad,payload.hex())


if __name__ == "__main__":
    unittest.main()
