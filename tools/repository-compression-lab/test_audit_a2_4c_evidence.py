"""Artifact audit unit tests, no timing or .NET execution."""
import copy
import json
import unittest
from audit_a2_4c_evidence import crc_table,verify_variant,verify_inventory,summary_for,VARIANTS,sha,vector_oracle

class AuditTests(unittest.TestCase):
    def test_published_crc(self):
        c=0xffffffff
        t=crc_table()
        for b in b"123456789":
            c=t[(c^b)&255]^(c>>8)
        self.assertEqual(c^0xffffffff,0xe3069283)

    def test_locked_vector_reference(self):
        self.assertEqual(vector_oracle(),dict(cases=17216,split_cases=51456,
            vectors_sha256="da78a2c08d220833240fefbc18647683119db8e0888538660a6c9ecbe604a85b"))

    def test_variant_mapping_and_scratch(self):
        r=dict(images={"C0":{"representation":"raw"},"C1":{"representation":"compressed"}},
               stored_frames=[dict(raw_bytes=100,stored_bytes=20,encoding=1)])
        for v in VARIANTS:
            lane="C0" if v.startswith("C0") else "C1"
            sample=dict(variant=v,lane=lane,result=dict(reuse_requested=True,
                payload_scratch_bytes=0 if lane=="C0" else 120))
            if v in ("C0H","B2"):sample["result"]["crc_backend"]="sse42-x64"
            self.assertEqual(verify_variant(sample,v,"sse42-x64",r),lane)
            bad=copy.deepcopy(sample)
            bad["result"]["payload_scratch_bytes"]+=1
            with self.assertRaises(ValueError):verify_variant(bad,v,"sse42-x64",r)
            bad=copy.deepcopy(sample)
            bad["result"]["crc_backend"]="portable"
            with self.assertRaises(ValueError):verify_variant(bad,v,"sse42-x64",r)

    def test_raw_fallback(self):
        r=dict(images={"C0":{"representation":"raw"},"C1":{"representation":"raw"}})
        s=dict(variant="B2",lane="C1",result=dict(reuse_requested=True,payload_scratch_bytes=0,crc_backend="arm64-crc"))
        self.assertEqual(verify_variant(s,"B2","arm64-crc",r),"C1")

    def test_summary_symmetric_ratios(self):
        m={}
        for b in range(4):
            for v,value in zip(VARIANTS,(100,50,150,120)):
                m["t","first",b,v]={"wall":value,"cpu":0}
        s=summary_for(m,"t","first")
        self.assertEqual(s["ratios"]["B2/B1"]["wall"]["median"],.8)
        self.assertEqual(s["ratios"]["B2/C0H"]["wall"]["median"],2.4)
        self.assertIsNone(s["ratios"]["C0H/C0"]["cpu"])

    def test_inventory_and_hash(self):
        f={"a":b"a","complete.json":json.dumps({"files":{"a":sha(b"a")}}).encode()}
        verify_inventory(f.__getitem__,list(f))
        for bad in (["complete.json"],["a","a","complete.json"],["a","complete.json","../x"]):
            with self.assertRaises(ValueError):verify_inventory(f.__getitem__,bad)
        f["a"]=b"b"
        with self.assertRaises(ValueError):verify_inventory(f.__getitem__,list(f))

if __name__=="__main__":
    unittest.main()
