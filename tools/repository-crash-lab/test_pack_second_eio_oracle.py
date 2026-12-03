"""Synthetic counterexamples for the second snapshot fault contract."""
import copy
import json
import unittest
from test_pack_fd_lifecycle import synthetic,run
from pack_native_eio_oracle import TARGETS,PREFIX,REQUEST
from pack_second_eio_oracle import check_marker
from integrated_crash_oracle import sha


def fixture(mode=None):
    traces,markers=synthetic()
    root=traces["11"].splitlines()
    ix=[i for i,l in enumerate(root) if 'openat(3</fixture>, "."' in l][1]
    stamp=int(root[ix].split(".")[0])
    marker=dict(kind="first-pack-snapshot-complete",pid=11,lease_fd=3,
                names=["anchor.lab","intent.lab","pack.lab"],files={},verifier=markers[0],authority="NONE")
    line=json.dumps(marker,separators=(",",":"))+"\n"
    w=f'{stamp-1}.100000 write(1<pipe:[9]>, {json.dumps(line)}, {len(line)}) = {len(line)}'
    rd=f'{stamp-1}.200000 read(0<pipe:[8]>, "continue\\n", 64) = 9'
    barrier=dict(marker=marker,pipes=dict(stdin=8,stdout=9),line=line)
    root[ix:ix]=[w,rd]
    if mode:
        child=traces["31"].splitlines()
        original_reads=[l for l in child if "pread64(" in l]
        start=int(original_reads[0].split(".")[0])
        last=child[-1]
        child=[l for l in child if "pread64(" not in l and l!=last]
        for j,(o,n) in enumerate(PREFIX[mode]):
            child.append(f'{start+j}.000000 pread64(4</fixture/pack.lab>, "data", {n}, {o}) = {n}')
        o,n=REQUEST[mode]
        child.append(f'{start+len(PREFIX[mode])}.000000 pread64(4</fixture/pack.lab>, 0x1234, {n}, {o}) = -1 EIO (Input/output error)')
        child.append(last)
        traces["31"]="\n".join(child)
        traces["30"]=traces["30"].replace("exit_group(0)","exit_group(1)")
        # Remove only the second retained seek/reads and final result.
        root=[l for i,l in enumerate(root) if not (i>ix+2 and
                ("lseek(4</fixture/pack.lab>" in l or "read(4</fixture/pack.lab>" in l or "write(1<" in l))]
        root[-1]=root[-1].replace("exit_group(0)","exit_group(1)")
    traces["11"]="\n".join(root)
    return traces,markers,barrier


class SecondSnapshotTests(unittest.TestCase):
    def test_control_and_second_fault(self):
        for mode in (None,*TARGETS):
            t,m,b=fixture(mode)
            p=run(t,m,checkpoint=b,second_snapshot=True,second_fault=mode)
            self.assertTrue(p["continuous"] and p["second_snapshot_checkpoint"])
            self.assertEqual(p["phases"][0]["retained_reads"],[65536,314,0])
            self.assertEqual(len(p["phases"]),2)
            if mode:
                self.assertEqual(p["phases"][1]["reads"][-1]["errno"],5)
                self.assertEqual(p["phases"][1]["retained_reads"],[])
            wrong=copy.deepcopy(b);wrong["marker"]["verifier"]["pid"]=99
            with self.assertRaises(ValueError):
                run(t,m,checkpoint=wrong,second_snapshot=True,second_fault=mode)
            for k,changed in (("11",t["11"].replace("pipe:[8]","pipe:[80]")),
                              ("21","\n".join(l for l in t["21"].splitlines() if "pread64(" not in l)),
                              ("11",t["11"].replace('read(4</fixture/pack.lab>, "data", 65536) = 0',
                                                    'read(4</fixture/pack.lab>, "data", 65536) = 1',1))):
                with self.assertRaises(ValueError):
                    run(dict(t,**{k:changed}),m,checkpoint=b,second_snapshot=True,second_fault=mode)
            # Relocate the marker before the first retained close.
            lines=t["11"].splitlines()
            wi=next(i for i,l in enumerate(lines) if 'write(1<' in l)
            ri=wi+1
            base=int(lines[wi].split(".")[0])-1
            moved=[f"{base}.100000 "+lines[wi].split(" ",1)[1],
                   f"{base}.200000 "+lines[ri].split(" ",1)[1]]
            bad=[l for i,l in enumerate(lines) if i not in (wi,ri)]+moved
            bad.sort(key=lambda l:float(l.split()[0]))
            with self.assertRaises(ValueError):
                run(dict(t,**{"11":"\n".join(bad)}),m,checkpoint=b,second_snapshot=True,second_fault=mode)
            if mode:
                with self.assertRaises(ValueError):
                    run(dict(t,**{"31":t["31"].replace("EIO","EINVAL")}),m,
                        checkpoint=b,second_snapshot=True,second_fault=mode)
                with self.assertRaises(ValueError):
                    run(dict(t,**{"30":t["30"].replace("exit_group(1)","exit_group(0)")}),m,
                        checkpoint=b,second_snapshot=True,second_fault=mode)

    def test_marker_binds_first_actual_bytes(self):
        images={"anchor.lab":b"a","intent.lab":b"i","pack.lab":b"p"}
        before=dict(members={n:dict(inode=[1,j]) for j,n in enumerate(images)})
        receipt=dict(pid=20,fd=4)
        marker=dict(kind="first-pack-snapshot-complete",pid=11,lease_fd=3,
                    names=sorted(images),files={n:dict(bytes=len(v),sha256=sha(v),
                        inode=before["members"][n]["inode"]) for n,v in images.items()},
                    verifier=receipt,authority="NONE")
        check_marker(marker,11,3,receipt,images,before)
        for key,val in (("sha256","bad"),("bytes",0),("inode",[1,99])):
            bad=copy.deepcopy(marker)
            bad["files"]["pack.lab"][key]=val
            with self.assertRaises(ValueError):
                check_marker(bad,11,3,receipt,images,before)
