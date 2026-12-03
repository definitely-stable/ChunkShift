import copy
import unittest
from test_pack_retained_eio_oracle import fixture
from test_pack_fd_lifecycle import run
from test_pack_instability_oracle import synthetic_states
from pack_retained_instability_oracle import transition,refusal,trace_bytes


class RetainedInstabilityTests(unittest.TestCase):
    def test_completed_read_then_refusal(self):
        t,m,b=fixture()
        p=run(t,m,checkpoint=b)
        self.assertEqual(len(p["phases"]),2)
        root=t["11"].splitlines()
        ix=next(i for i,l in enumerate(root) if 'close(4</fixture/pack.lab>)' in l)
        tick=int(root[ix].split(".")[0])
        root=root[:ix+1]+[f"{tick+1}.000000 close(3</fixture>) = 0",
                         f"{tick+2}.000000 exit_group(1) = ?"]
        t={k:v for k,v in t.items() if k in ("11","20","21")};t["11"]="\n".join(root);m=m[:1]
        p=run(t,m,checkpoint=b,retained_changed=True)
        self.assertTrue(p["continuous"] and p["retained_changed"])
        self.assertEqual(p["phases"][0]["retained_reads"],[65536,314,0])
        for bad in (dict(t,**{"11":t["11"].replace('"data", 65536) = 314','"data", 65536) = 313')}),
                    dict(t,**{"11":t["11"].replace("pipe:[8]","pipe:[80]")}),
                    dict(t,**{"11":t["11"].replace("exit_group(1)","exit_group(0)")}),
                    dict(t,**{"21":"\n".join(l for l in t["21"].splitlines() if "pread64(" not in l)})):
            with self.assertRaises(ValueError):
                run(bad,m,checkpoint=b,retained_changed=True)
        with self.assertRaises(ValueError):
            run(t,m,checkpoint=b,retained_changed=True,retained_fault="native-header")

    def test_stamp_only_and_byte_change(self):
        for mode in ("control","in-place","metadata-only"):
            b,c,f,s=synthetic_states("in-place" if mode=="in-place" else "control")
            b["members"]["pack.lab"].update(mtime_ns=2_000_000_000,ctime_ns=3_000_000_000)
            c["members"]["pack.lab"].update(mtime_ns=2_000_000_000,ctime_ns=3_000_000_000)
            if mode!="control":
                c["members"]["pack.lab"]["mtime_ns"]-=1_000_000_000
            p=transition(mode,b,c,f,s)
            self.assertEqual(p["stamp_changed"],mode!="control")
            self.assertEqual(p["byte_equal"],mode!="in-place")
            bad=copy.deepcopy(c);bad["members"]["pack.lab"]["inode"]=[1,99]
            with self.assertRaises(ValueError):
                transition(mode,b,bad,f,s)
            if mode=="metadata-only":
                with self.assertRaises(ValueError):
                    transition(mode,b,b,f,s)

    def test_trace_prefix_and_refusal(self):
        before=b"a"*4096;after=b"b"*4096
        proof={"phases":[{"fd":4}]}
        trace='1.000000 pread64(4</fixture/pack.lab>, "'+"a"*64+'", 64, 0) = 64'
        later=trace.replace("1.000000","3.000000").replace("a"*64,"b"*64)
        root='2.000000 read(4</fixture/pack.lab>, "'+"b"*4096+'"..., 65536) = 65536'
        # Dictionary iteration order must not override actual time order.
        p=trace_bytes(root,{"30":later,"20":trace},"/fixture",proof,before,after)
        self.assertFalse(p["header_equal"])
        self.assertEqual(p["retained_prefix_bytes"],4096)
        for traces,reads,want_after in (
                ({"20":trace},root,before),
                ({"30":later},root,after),
                ({"20":trace.replace("a"*64,"b"*64),"30":later.replace("b"*64,"a"*64)},root,after),
                ({"20":trace,"21":trace.replace("1.000000","1.500000")},root,after),
                ({"20":trace},root.replace("b"*4096,"b"*64),after),
                ({"20":trace},root.replace("b"*4096,"b"*4095+"c"),after)):
            with self.assertRaises(ValueError):
                trace_bytes(reads,traces,"/fixture",proof,before,want_after)
        err="Traceback (most recent call last):\n in read_pack\nValueError: Pack changed during verification\n"
        refusal(1,"",err,[])
        with self.assertRaises(ValueError):
            refusal(1,"",err.replace("Pack changed during verification","verifier bytes differ"),[])
