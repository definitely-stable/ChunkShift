import unittest
from test_pack_retained_eio_oracle import fixture
from test_pack_fd_lifecycle import run
from pack_retained_namespace_oracle import normalize,retained_bytes
from pack_retained_instability_oracle import refusal


def detached_fixture(style):
    t,m,b=fixture()
    lines=t["11"].splitlines()
    start=next(i for i,l in enumerate(lines) if "lseek(4</fixture/pack.lab>" in l)
    end=next(i for i,l in enumerate(lines) if "close(4</fixture/pack.lab>)" in l)
    tick=int(lines[end].split(".")[0])
    tag="4</fixture/pack.lab>(deleted)" if style==0 else "4</fixture/pack.lab (deleted)>"
    root=lines[:start]+[l.replace("4</fixture/pack.lab>",tag) for l in lines[start:end+1]]
    root += [f"{tick+1}.000000 close(3</fixture>) = 0",f"{tick+2}.000000 exit_group(1) = ?"]
    t={k:v for k,v in t.items() if k in ("11","20","21")}
    t["11"]="\n".join(root)
    return t,m[:1],b,tag


class RetainedNamespaceTests(unittest.TestCase):
    def test_projection_and_strict_lifecycle(self):
        for style in (0,1):
            t,m,b,tag=detached_fixture(style)
            projected=normalize(t,"/fixture",b)
            proof=run(projected,m,checkpoint=b,retained_changed=True)
            self.assertTrue(proof["continuous"] and proof["retained_changed"])
            self.assertEqual(proof["phases"][0]["retained_reads"],[65536,314,0])
            for bad in (
                dict(t,**{"11":t["11"].replace(tag,"4</fixture/pack.lab>",1)}),
                dict(t,**{"11":t["11"].replace("lseek("+tag,"dup("+tag)}),
                dict(t,**{"11":t["11"].replace("close("+tag+")","close(9"+tag[1:]+")")}),
                dict(t,**{"21":t["21"]+"\n1000.000000 close("+tag+") = 0"}),
                dict(t,**{"11":t["11"]+"\n1000.000000 read(9</fixture/pack.lab (deleted)>, \"\", 65536) = 0"}),
                dict(t,**{"21":t["21"]+"\n1000.000000 close(9</fixture/pack.lab>(deleted)) = 0"}),
                dict(t,**{"11":t["11"].replace(tag,"4</fixture/pack.lab (deleted)>" if style==0 else "4</fixture/pack.lab>(deleted)",1)}),
                dict(t,**{"11":t["11"].replace("continue\\n","incorrect\\n")})):
                with self.assertRaises(ValueError):
                    normalize(bad,"/fixture",b)
            wrong=dict(projected,**{"11":projected["11"].replace('"data", 65536) = 314','"data", 65536) = 313')})
            with self.assertRaises(ValueError):
                run(wrong,m,checkpoint=b,retained_changed=True)

    def test_actual_detached_tail_and_prefix(self):
        raw=b"a"*65850
        header='1.000000 pread64(4</fixture/pack.lab>, "'+"a"*64+'", 64, 0) = 64'
        root='2.000000 read(4</fixture/pack.lab>, "'+"a"*4096+'"..., 65536) = 65536\n'
        root+='3.000000 read(4</fixture/pack.lab>, "'+"a"*314+'", 65536) = 314\n'
        root+='4.000000 read(4</fixture/pack.lab>, "", 65536) = 0'
        proof={"phases":[{"fd":4}]}
        p=retained_bytes(root,{"20":header},"/fixture",proof,raw)
        self.assertTrue(p["detached"] and p["header_equal"])
        with self.assertRaises(ValueError):
            retained_bytes(root.replace("a"*314,"b"*314),{"20":header},"/fixture",proof,raw)
        with self.assertRaises(ValueError):
            retained_bytes(root.replace('= 0','= 1'),{"20":header},"/fixture",proof,raw)
