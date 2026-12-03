import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from reconciliation_second_snapshot import cache_evidence_name
from pack_native_eio_oracle import no_second_snapshot,output_inventory,TARGETS
from test_pack_fd_lifecycle import synthetic,run
from pack_retained_eio_oracle import retained_plan,check_refusal


def fixture(mode=None):
    traces,markers=synthetic()
    root=traces["11"].splitlines()
    ix=next(i for i,l in enumerate(root) if "lseek(4</fixture/pack.lab>" in l)
    stamp=int(root[ix].split(".")[0])
    marker=dict(kind="verified-before-retained-read",pid=11,lease_fd=3,pack_fd=4,
                verifier=markers[0],authority="NONE")
    line=json.dumps(marker,separators=(",",":"))+"\n"
    pipe_write=f'{stamp-1}.100000 write(1<pipe:[9]>, {json.dumps(line)}, {len(line)}) = {len(line)}'
    pipe_read=f'{stamp-1}.200000 read(0<pipe:[8]>, "continue\\n", 64) = 9'
    barrier=dict(marker=marker,pipes=dict(stdin=8,stdout=9),line=line)
    if mode is None:
        root[ix:ix]=[pipe_write,pipe_read]
    else:
        root=root[:ix]+[pipe_write,pipe_read,root[ix]]
        counts={"native-header":[],"native-payload":[8192],"native-tail":[65536]}[mode]
        for j,count in enumerate(counts,1):
            root.append(f'{stamp+j}.000000 read(4</fixture/pack.lab>, "data", 65536) = {count}')
        k=stamp+len(counts)+1
        root += [f'{k}.000000 read(4</fixture/pack.lab>, 0x1234, 65536) = -1 EIO (Input/output error)',
                 f'{k+1}.000000 close(4</fixture/pack.lab>) = 0',
                 f'{k+2}.000000 close(3</fixture>) = 0',
                 f'{k+3}.000000 exit_group(1) = ?']
        markers=markers[:1]
        traces={k:v for k,v in traces.items() if k in ("11","20","21")}
    traces["11"]="\n".join(root)
    return traces,markers,barrier


class RetainedTests(unittest.TestCase):
    def test_control_and_fault_lifecycle(self):
        for mode in (None,"native-header","native-payload","native-tail"):
            t,m,b=fixture(mode)
            row=run(t,m,checkpoint=b,retained_fault=mode)
            self.assertTrue(row["checkpoint_verified"])
            if mode:
                self.assertEqual(row["phases"][0]["retained_reads"][-1]["errno"],5)
                self.assertEqual(len(row["phases"]),1)
            for bad in (dict(t,**{"11":t["11"].replace("pipe:[8]","pipe:[80]")}),
                        dict(t,**{"11":t["11"].replace("continue\\n","incorrect\\n")}),
                        dict(t,**{"21":"\n".join(l for l in t["21"].splitlines() if "pread64(" not in l)}),
                        dict(t,**{"11":t["11"].replace('lseek(4</fixture/pack.lab>, 0, SEEK_SET) = 0',
                              'lseek(4</fixture/pack.lab>, 1, SEEK_SET) = 1',1)})):
                with self.assertRaises(ValueError):
                    run(bad,m,checkpoint=b,retained_fault=mode)
            bad=dict(b,pipes=dict(stdin=8,stdout=8))
            with self.assertRaises(ValueError):
                run(t,m,checkpoint=bad,retained_fault=mode)

    def test_partial_and_late_error(self):
        tag="4</fixture/pack.lab>"
        err=f"read({tag}, 0x1234, 65536) = -1 EIO (Input/output error)"
        for prefix,mode in (([],"native-header"),([8192],"native-payload"),([65536],"native-tail")):
            calls=[f'read({tag}, "data", 65536) = {n}' for n in prefix]+[err]
            self.assertEqual(retained_plan(calls,tag,mode)[-1]["errno"],5)
            for bad in (calls[:-1],calls+[err],calls[:-1]+[err.replace("EIO","EINVAL")]):
                with self.assertRaises(ValueError):
                    retained_plan(bad,tag,mode)
        with self.assertRaises(ValueError):
            retained_plan([f'read({tag}, "data", 65536) = 8191',err],tag,"native-payload")

    def test_refusal_no_result(self):
        err="Traceback (most recent call last):\n in read_pack\n part=os.read(fd, 65536)\nOSError: [Errno 5] Input/output error\n"
        check_refusal(1,"",err,[])
        for code,out,emitted in ((0,"",[]),(1,"{}",[]),(1,"",["snapshot"])):
            with self.assertRaises(ValueError):
                check_refusal(code,out,err,emitted)

    def test_checkpoint_cache_namespace(self):
        for suite in ("sha256","blake3"):
            for mode in TARGETS:
                label=suite+"-"+mode+"-fault"
                with TemporaryDirectory() as tmp:
                    evidence=Path(tmp)
                    old=evidence/cache_evidence_name(label)
                    self.assertEqual(old.name,label+"-second-cache.json")
                    old.touch()
                    with self.assertRaises(ValueError):
                        no_second_snapshot(evidence,label)
                    old.unlink()
                    new=evidence/cache_evidence_name(label,retained=True)
                    new.touch()
                    self.assertEqual(new.name,"checkpoint-"+label+"-post-transition-cache.json")
                    no_second_snapshot(evidence,label)
                    self.assertEqual(output_inventory(evidence,label,True),set())
                    # No filtering out actual second-phase receipts or images.
                    for name in (label+"-second-ready.json",label+"-second.stdout",
                                 label+"-second-fd-inventory.json",label+"-second-pack-fdinfo.txt"):
                        p=evidence/name
                        p.touch()
                        with self.assertRaises(ValueError):
                            no_second_snapshot(evidence,label)
                        p.unlink()
                    p=evidence/("snapshot-"+label+"-second-pack.lab.bin")
                    p.touch()
                    with self.assertRaises(ValueError):
                        output_inventory(evidence,label,True)
