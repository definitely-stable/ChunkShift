import copy
import stat
import unittest
from test_pack_second_eio_oracle import fixture
from test_pack_fd_lifecycle import run
from pack_instability_oracle import CASES,transition,second_diagnostic,refusal
from integrated_crash_oracle import sha


def synthetic_states(mode):
    raw=bytes(65850);alt=raw[:16]+b"\1"+raw[17:]
    first={"anchor.lab":bytes(160),"intent.lab":bytes(384),"pack.lab":raw}
    second=dict(first)
    if mode=="remove":
        del second["pack.lab"]
    elif mode in ("in-place","different-replace"):
        second["pack.lab"]=alt
    def state(images,replaced):
        return dict(directory=dict(inode=[1,1],mode=stat.S_IFDIR|0o700,uid=1000,gid=1000,nlink=2),
                    members={n:dict(inode=[1,99 if n=="pack.lab" and replaced else j+2],
                        mode=stat.S_IFREG|0o600,uid=1000,gid=1000,nlink=1,size=len(v),sha256=sha(v))
                        for j,(n,v) in enumerate(images.items())},peer_name=None,peer=None)
    return state(first,False),state(second,mode in ("identical-replace","different-replace")),first,second


class InstabilityTests(unittest.TestCase):
    def test_exact_transitions_and_marker(self):
        for mode in CASES:
            b,c,f,s=synthetic_states(mode)
            transition(mode,b,c,f,s)
            receipt=None if mode=="remove" else dict(pid=30,fd=4)
            marker=dict(kind="second-pack-snapshot-diagnostic",pid=11,lease_fd=3,names=sorted(s),
                        files={n:dict(bytes=len(v),sha256=sha(v),inode=c["members"][n]["inode"]) for n,v in s.items()},
                        verifier=receipt,authority="NONE")
            second_diagnostic(marker,11,3,receipt,s,c)
            bad=copy.deepcopy(marker)
            bad["files"]["anchor.lab"]["inode"]=[1,999]
            with self.assertRaises(ValueError):
                second_diagnostic(bad,11,3,receipt,s,c)
            changed=copy.deepcopy(c)
            changed["members"]["intent.lab"]["sha256"]="bad"
            with self.assertRaises(ValueError):
                transition(mode,b,changed,f,s)
            if mode!="control":
                with self.assertRaises(ValueError):
                    transition(mode,b,b,f,f)

    def test_two_full_phases_and_absence(self):
        for removed in (False,True):
            traces,markers,barrier=fixture()
            root=traces["11"].splitlines()
            root=[l for l in root if '"result", 6)' not in l]
            root[-1]=root[-1].replace("exit_group(0)","exit_group(1)")
            if removed:
                ix=[i for i,l in enumerate(root) if ', "pack.lab",' in l][1]
                root[ix]=root[ix].split(" = ")[0]+" = -1 ENOENT (No such file or directory)"
                root=root[:ix+1]+[l for l in root[ix+1:] if "</fixture/pack.lab>" not in l and "vfork()" not in l]
                traces={k:v for k,v in traces.items() if k not in ("30","31")}
                markers=markers[:1]
            traces["11"]="\n".join(root)
            p=run(traces,markers,checkpoint=barrier,second_snapshot=True,unstable=True,second_absent=removed)
            self.assertTrue(p["continuous"] and p["unstable"])
            self.assertEqual(p["phases"][1]["present"],not removed)
            with self.assertRaises(ValueError):
                run(traces,markers,checkpoint=barrier,second_snapshot=True,unstable=True,second_absent=not removed)
            with self.assertRaises(ValueError):
                run(dict(traces,**{"11":traces["11"].replace("exit_group(1)","exit_group(0)")}),markers,
                    checkpoint=barrier,second_snapshot=True,unstable=True,second_absent=removed)
        err="Traceback (most recent call last):\n in main\nValueError: unstable integrated snapshot\n"
        refusal(1,"",err,[])
        with self.assertRaises(ValueError):
            refusal(1,"{}",err,[])
