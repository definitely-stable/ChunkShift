"""Independent evidence-auditor regression tests, no network or native codecs."""
import copy
import json
import unittest
from audit_a2_1a_evidence import canonical,sha,order_for,verify_pack,verify_seal,strict,paired_summary

class EvidenceTests(unittest.TestCase):
    def fixture(self):
        tag="win-versioned-sha256-p0"
        frames=[dict(Key="a"*64,Length=200,Offset=0,Sha256="b"*64,Live=True),
                dict(Key="c"*64,Length=300,Offset=200,Sha256="d"*64,Live=False)]
        plan=dict(SourceSha256="e"*64,RawPhysicalBytes=804,Frames=frames)
        lock=dict(chunks=2,raw_bytes=804,candidate_bytes=518,candidate_sha256="f"*64,plan_sha256=canonical(plan))
        vector=[dict(ordinal=i,key=f["Key"],raw_bytes=f["Length"],stored_bytes=size,encoding=1)
                for i,(f,size) in enumerate(zip(frames,[50,100]))]
        order=order_for(2)
        expected={}
        for lane,sizes in (("C0",[200,300]),("C1",[50,100])):
            expected[lane]={}
            for name,indices in (("random",order),("sequential",[0,1])):
                logical=sum(frames[i]["Length"] for i in indices)
                expected[lane][name]=dict(Count=len(indices),LogicalBytes=logical,FetchedBytes=sum(sizes[i] for i in indices),
                    MaterializedRawBytes=logical,OutputSha256="1"*64)
        report=dict(tag=tag,suite="sha256",plan_sha256=canonical(plan),raw_sha256="2"*64,
                    candidate_sha256="f"*64,raw_bytes=804,candidate_bytes=518,stored_frames=vector,
                    images=dict(C0=dict(file="source.raw",sha256="2"*64,physical_bytes=804,representation="raw"),
                                C1=dict(file="C1-source.cslab2",sha256="f"*64,physical_bytes=518,representation="compressed")),
                    random_order=order,expected=expected)
        return plan,report,lock,tag

    def test_exact(self):
        p,r,l,t=self.fixture()
        self.assertEqual(verify_pack(p,r,l,t)[2],r["expected"])

    def test_same_total_different_random_traffic(self):
        p,r,l,t=self.fixture()
        r["stored_frames"][0]["stored_bytes"]+=1
        r["stored_frames"][1]["stored_bytes"]-=1
        with self.assertRaises(ValueError):verify_pack(p,r,l,t)

    def test_extent_and_order_drift(self):
        p,r,l,t=self.fixture()
        for field,value in (("ordinal",1),("key","3"*64),("encoding",0),("stored_bytes",201)):
            bad=copy.deepcopy(r);bad["stored_frames"][0][field]=value
            with self.assertRaises(ValueError):verify_pack(p,bad,l,t)

    def test_read_and_restore_drift(self):
        p,r,l,t=self.fixture()
        for field,value in (("FetchedBytes",1),("OutputSha256","4"*64)):
            bad=copy.deepcopy(r);bad["expected"]["C1"]["random"][field]=value
            with self.assertRaises(ValueError):verify_pack(p,bad,l,t)

    def test_fallback_drift(self):
        p,r,l,t=self.fixture();r["images"]["C1"]=r["images"]["C0"]
        with self.assertRaises(ValueError):verify_pack(p,r,l,t)

    def test_plan_and_candidate_drift(self):
        p,r,l,t=self.fixture()
        bad=copy.deepcopy(p);bad["Frames"][0]["Live"]=False
        with self.assertRaises(ValueError):verify_pack(bad,r,l,t)
        r["candidate_sha256"]="0"*64
        with self.assertRaises(ValueError):verify_pack(p,r,l,t)

    def test_seal_and_inventory(self):
        files={"a":b"a","complete.json":json.dumps({"files":{"a":sha(b"a")}}).encode()}
        verify_seal(files.__getitem__,list(files))
        for names in (["complete.json"],["a","a","complete.json"],["a","complete.json","extra"]):
            with self.assertRaises(ValueError):verify_seal(files.__getitem__,names)
        files["a"]=b"b"
        with self.assertRaises(ValueError):verify_seal(files.__getitem__,list(files))

    def test_strict_json(self):
        for body in (b'{"x":1,"x":2}',b'{"x":NaN}'):
            with self.assertRaises(ValueError):strict(body)

    def test_pair_ratios_and_zero_denominator(self):
        m={}
        for b in range(4):
            m[("t","first",b,"C0")]={"wall":10,"cpu":0}
            m[("t","first",b,"C1")]={"wall":10*(b+1),"cpu":10}
        result=paired_summary(m,"t","first")
        self.assertEqual(result["ratios"]["wall"],dict(median=2.5,minimum=1,maximum=4))
        self.assertIsNone(result["ratios"]["cpu"])

if __name__=="__main__":unittest.main()
