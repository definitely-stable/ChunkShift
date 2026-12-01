"""Fail-closed unit tests for source slice and reachability ledger validation."""
import hashlib
from pathlib import Path
import tempfile
import unittest

from compression_a1e0 import verify_trace, reachability, group_geometry

def sha(b):
    return hashlib.sha256(b).hexdigest()


class TraceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "fixture.bin"
        self.chunks = [b"a"*131072, b"b"*131072, b"c"*131072]
        self.keys = [sha(b) for b in self.chunks]
        self.path.write_bytes(self.chunks[0]+self.chunks[1]+self.chunks[0]+self.chunks[2])
        self.spec = dict(path=self.path, bytes=self.path.stat().st_size, sha256=sha(self.path.read_bytes()))
        self.row = dict(suite="sha256",source_sha256=self.spec["sha256"],logical_bytes=self.spec["bytes"],
            raw_physical_bytes=393216+168+204,unique_bytes=393216,
            packs=[dict(Ordinal=0,PhysicalBytes=393216+168+204,
                Frames=[dict(Key=k,Length=131072) for k in self.keys])],
            occurrences=[dict(Key=self.keys[i],Length=131072,Sha256=self.keys[i],Pack=0) for i in [0,1,0,2]])

    def test_exact_slice_and_repeat(self):
        seen = verify_trace(self.row,self.spec,"sha256")
        self.assertEqual(len(seen),3)

    def test_wrong_slice(self):
        self.row["occurrences"][0]["Sha256"] = self.keys[1]
        with self.assertRaises(ValueError):
            verify_trace(self.row,self.spec,"sha256")

    def test_wrong_location(self):
        self.row["occurrences"][0]["Pack"] = 1
        with self.assertRaises(ValueError):
            verify_trace(self.row,self.spec,"sha256")

    def test_missing_occurrence(self):
        self.row["occurrences"].pop()
        with self.assertRaises(ValueError):
            verify_trace(self.row,self.spec,"sha256")

    def test_shared_key_mismatch(self):
        with self.assertRaises(ValueError):
            reachability({"k":(1,"a")},{"k":(1,"b")})

    def test_reachability_and_geometry(self):
        old = verify_trace(self.row,self.spec,"sha256")
        added = sha(b"d")
        summary,live = reachability(old,{self.keys[0]:old[self.keys[0]],added:(1,added)})
        self.assertEqual((summary["shared_chunks"],summary["removed_chunks"],summary["added_chunks"]),(1,2,1))
        c1,c2,c3 = [group_geometry(self.row,live,l) for l in ("C1","C2","C3")]
        self.assertEqual((c1["full_groups"],c1["partial_groups"],c1["dead_groups"]),(1,0,2))
        self.assertEqual((c2["full_groups"],c2["partial_groups"],c2["dead_groups"]),(0,1,1))
        self.assertEqual(c2["hybrid_rewrite_raw_bytes"],131072)
        self.assertEqual(c2["hybrid_decode_raw_bytes"],262144)
        self.assertEqual(c2["keep_dead_raw_bytes"],131072)
        self.assertEqual(c3["keep_dead_raw_bytes"],262144)

    def test_never_cross_pack_boundary(self):
        f=self.row["packs"][0]["Frames"]
        row=dict(self.row,packs=[dict(Ordinal=0,Frames=f[:1]),dict(Ordinal=1,Frames=f[1:])])
        g=group_geometry(row,set(self.keys),"C3")
        self.assertEqual([x["pack"] for x in g["geometry"]],[0,1])
        self.assertEqual(g["full_groups"],2)


if __name__ == "__main__":
    unittest.main()
