import copy
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from test_pack_second_eio_oracle import fixture
from test_pack_fd_lifecycle import run
from test_pack_instability_oracle import synthetic_states
from pack_appearance_oracle import transition,diagnostic
from pack_native_eio_oracle import output_inventory,no_phase_verifier
from integrated_crash_oracle import sha


def absent_fixture(appear):
    traces,markers,b=fixture()
    root=traces["11"].splitlines()
    ix=next(i for i,l in enumerate(root) if ', "pack.lab",' in l)
    end=next(i for i,l in enumerate(root) if 'write(1<' in l)
    root[ix]=root[ix].split(" = ")[0]+" = -1 ENOENT (No such file or directory)"
    root=root[:ix+1]+root[end:]
    marker=dict(b["marker"],names=["anchor.lab","intent.lab"],
                files={"anchor.lab":{},"intent.lab":{}},verifier=None)
    line=json.dumps(marker,separators=(",",":"))+"\n"
    w=next(i for i,l in enumerate(root) if 'write(1<' in l)
    root[w]=root[w].split("write(",1)[0]+f'write(1<pipe:[9]>, {json.dumps(line)}, {len(line)}) = {len(line)}'
    b=dict(b,marker=marker,line=line)
    del traces["20"];del traces["21"]
    if appear:
        root=[l for l in root if '"result", 6)' not in l]
        root[-1]=root[-1].replace("exit_group(0)","exit_group(1)")
        markers=markers[1:]
    else:
        ix=[i for i,l in enumerate(root) if ', "pack.lab",' in l][1]
        root[ix]=root[ix].split(" = ")[0]+" = -1 ENOENT (No such file or directory)"
        root=root[:ix+1]+[l for l in root[ix+1:] if "</fixture/pack.lab>" not in l and "vfork()" not in l]
        del traces["30"];del traces["31"];markers=[]
    traces["11"]="\n".join(root)
    return traces,markers,b


class AppearanceTests(unittest.TestCase):
    def test_absence_then_present_or_absent(self):
        for appear in (False,True):
            t,m,b=absent_fixture(appear)
            p=run(t,m,checkpoint=b,second_snapshot=True,first_absent=True,
                  second_absent=not appear,unstable=appear)
            self.assertTrue(p["continuous"] and p["first_absent"])
            self.assertEqual([x["present"] for x in p["phases"]],[False,appear])
            for bad in (dict(t,**{"11":t["11"].replace("ENOENT","EIO",1)}),
                        dict(t,**{"11":t["11"].replace("pipe:[8]","pipe:[80]")})):
                with self.assertRaises(ValueError):
                    run(bad,m,checkpoint=b,second_snapshot=True,first_absent=True,
                        second_absent=not appear,unstable=appear)
            with self.assertRaises(ValueError):
                run(t,m,checkpoint=b,second_snapshot=True,first_absent=True,
                    second_absent=appear,unstable=appear)
            wrong=copy.deepcopy(b);wrong["marker"]["verifier"]=dict(pid=20,fd=4)
            with self.assertRaises(ValueError):
                run(t,m,checkpoint=wrong,second_snapshot=True,first_absent=True,
                    second_absent=not appear,unstable=appear)

    def test_transition_and_no_ownership(self):
        for name,oldmode in (("absent-control","control"),("exact-appear","control"),
                             ("foreign-appear","different-replace")):
            b,c,f,s=synthetic_states(oldmode);raw=f.pop("pack.lab");del b["members"]["pack.lab"]
            if name=="absent-control":
                s.pop("pack.lab");del c["members"]["pack.lab"]
            row=transition(name,b,c,f,s,raw,0)
            self.assertFalse(row["owned"])
            with self.assertRaises(ValueError):
                transition(name,b,c,f,s,raw,4)
            receipt=dict(pid=30,fd=4) if "pack.lab" in s else None
            m=dict(kind="second-pack-snapshot-diagnostic",pid=11,lease_fd=3,names=sorted(s),
                   files={n:dict(bytes=len(v),sha256=sha(v),inode=c["members"][n]["inode"]) for n,v in s.items()},
                   verifier=receipt,authority="NONE",owned=False,expected_owner_inode=0)
            diagnostic(m,11,3,receipt,s,c)
            with self.assertRaises(ValueError):
                diagnostic(dict(m,owned=True),11,3,receipt,s,c)

    def test_absent_output_inventory(self):
        with TemporaryDirectory() as tmp:
            p=Path(tmp);label="sha256-absent-control-observer"
            for n in ("anchor.lab","intent.lab"):
                (p/(label+"-"+n+".bin")).touch()
                for phase in ("first","second"):
                    (p/f"snapshot-{label}-{phase}-{n}.bin").touch()
            (p/f"snapshot-{label}.json").touch()
            self.assertEqual(len(output_inventory(p,label,False,absent=True)),7)
            (p/(label+"-pack.lab.bin")).touch()
            with self.assertRaises(ValueError):
                output_inventory(p,label,False,absent=True)
            (p/(label+"-first.stdout")).touch()
            with self.assertRaises(ValueError):
                no_phase_verifier(p,label,"first")
