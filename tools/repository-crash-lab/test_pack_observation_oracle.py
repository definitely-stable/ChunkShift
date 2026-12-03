import unittest
from copy import deepcopy
from integrated_crash_oracle import sha
from pathlib import Path
from pack_observation_oracle import CASES,MODES,verify,verifier_receipt,verify_inventory
from pack_lease_trace_oracle import witness,reject_unlock_control


class PackObservationOracleTests(unittest.TestCase):
    def make(self,mode):
        suite,name=mode.split("-",1)
        count,present,owned,verdict=CASES[name]
        raw=b"pack"
        fixture=dict(pack_id="02"*32)
        data={"anchor.lab":bytes(160),"intent.lab":bytes(192*count)}
        if present:
            data["pack.lab"]=raw
        files={n:dict(bytes=len(v),sha256=sha(v),inode=[1,i+5]) for i,(n,v) in enumerate(data.items())}
        before=dict(directory=dict(inode=[1,4]),members={
            n:dict(size=x["bytes"],sha256=x["sha256"],inode=x["inode"]) for n,x in files.items()})
        receipts=[dict(kind="pack-verified",pid=p,fd=4,inode=7,major=0,minor=1,mount=10,
                       pack_id=fixture["pack_id"],digest=sha(raw),length=len(raw),
                       suite=2 if suite=="sha256" else 1,frames=2,reader_closed=True)
                  for p in (12,13)] if present else []
        row=dict(pid=11,lease_fd=3,directory_inode=[1,4],names=sorted(files),files=files,
                 pair="EXACT_OBSERVED_ONLY",verdict=verdict,authority="NONE",stable_twice=True,
                 lease_closed=True,cloexec=True,contention="blocked",owned=owned,verifiers=receipts,
                 snapshots=[dict(phase=phase,names=sorted(files),files=deepcopy(files))
                            for phase in ("first","second")])
        return row,before,fixture,raw

    def test_exact_matrix_and_mutations(self):
        for mode in MODES:
            row,before,fixture,raw=self.make(mode)
            self.assertEqual(verify(mode,row,before,before,fixture,raw),row["verdict"])
            for field,value in (("authority","ADOPT"),("lease_closed",False),("stable_twice",False),
                                ("verdict","WRONG"),("owned",not row["owned"]),
                                ("pair","UNANCHORED_EXTENSION"),("files",{}),("snapshots",[])):
                bad=dict(row,**{field:value})
                with self.assertRaises(ValueError):
                    verify(mode,bad,before,before,fixture,raw)
            changed=deepcopy(row)
            changed["snapshots"][1]["files"]["anchor.lab"]["inode"]=[1,99]
            with self.assertRaises(ValueError):
                verify(mode,changed,before,before,fixture,raw)
            if row["verifiers"]:
                for field,value in (("pid",12),("fd",3),("inode",99),("digest","ff"*32),
                                    ("pack_id","ff"*32),("suite",0),("reader_closed",False),("frames",1)):
                    bad=deepcopy(row)
                    bad["verifiers"][1][field]=value
                    with self.assertRaises(ValueError):
                        verify(mode,bad,before,before,fixture,raw)
                with self.assertRaises(ValueError):
                    verify(mode,dict(row,verifiers=[]),before,before,fixture,raw)
            with self.assertRaises(ValueError):
                verify(mode,row,before,{},fixture,raw)

    def test_ready_receipt_must_match_identity(self):
        row,before,fixture,raw=self.make("sha256-prepared-present")
        receipt=row["verifiers"][0]
        marker=dict(kind="pack-verifier-ready",**{
            k:receipt[k] for k in ("pid","fd","inode","major","minor","mount")})
        verifier_receipt(marker,receipt,12,4,[1,7],10,raw,"sha256",fixture)
        for k in ("pid","fd","inode","major","minor","mount"):
            bad=dict(marker)
            bad[k]+=1
            with self.assertRaises(ValueError):
                verifier_receipt(bad,receipt,12,4,[1,7],10,raw,"sha256",fixture)


    def test_inventory_independent_refusal(self):
        path=Path("/fixture")
        receipt={"fd":4}
        directory=[1,4]
        pack=[1,7]
        inventory={"0":dict(inode=[0,12],target="pipe:[12]"),
                   "4":dict(inode=pack,target="/fixture/pack.lab")}
        verify_inventory(inventory,receipt,directory,pack,path)
        for bad in ({}, {"5":inventory["4"]},
                    dict(inventory,**{"9":dict(inode=directory,target="/alias")}),
                    dict(inventory,**{"9":dict(inode=[1,8],target="/fixture")}),
                    dict(inventory,**{"4":dict(inode=[1,8],target="/fixture/pack.lab")}),
                    dict(inventory,**{"04":inventory["4"]})):
            with self.assertRaises(ValueError):
                verify_inventory(bad,receipt,directory,pack,path)

    def test_continuous_lease_witness(self):
        row={"pid":11,"lease_fd":3,"verifiers":[]}
        path=Path("/fixture")
        script=Path("/lab/observer.py")
        calls=[
            '1.000000 execve("/python", ["/python", "-B", "/lab/observer.py"], []) = 0',
            '2.000000 flock(3</fixture>, LOCK_EX|LOCK_NB) = 0',
            '3.000000 openat(3</fixture>, "anchor.lab", O_RDONLY) = 4</fixture/anchor.lab>',
            '4.000000 close(4</fixture/anchor.lab>) = 0',
            '5.000000 openat(3</fixture>, "intent.lab", O_RDONLY) = 4</fixture/intent.lab>',
            '6.000000 close(4</fixture/intent.lab>) = 0',
            '7.000000 openat(3</fixture>, "pack.lab", O_RDONLY) = -1 ENOENT (No such file or directory)',
            '10.000000 openat(3</fixture>, "anchor.lab", O_RDONLY) = 4</fixture/anchor.lab>',
            '11.000000 close(4</fixture/anchor.lab>) = 0',
            '12.000000 openat(3</fixture>, "intent.lab", O_RDONLY) = 4</fixture/intent.lab>',
            '13.000000 close(4</fixture/intent.lab>) = 0',
            '14.000000 openat(3</fixture>, "pack.lab", O_RDONLY) = -1 ENOENT (No such file or directory)',
            '15.000000 close(3</fixture>) = 0',
            '16.000000 write(1<pipe:[9]>, "result", 6) = 6',
        ]
        def trace(lines):
            return {"11":"\n".join(lines)}
        self.assertTrue(witness(trace(calls),row,path,script)["continuous"])
        gap=['8.000000 flock(3</fixture>, LOCK_UN) = 0',
             '9.000000 flock(3</fixture>, LOCK_EX|LOCK_NB) = 0']
        changed=trace(calls[:7]+gap+calls[7:])
        self.assertTrue(reject_unlock_control(changed,row,path,script)["rejected"])
        for extra in (gap,['8.000000 close(3</fixture>) = 0'],
                      ['8.000000 close_range(3, 10, 0) = 0'],
                      ['8.000000 dup(3</fixture>) = 5</fixture>'],
                      ['8.000000 dup2(4</other>, 3</fixture>) = 3</other>'],
                      ['8.000000 fcntl(3</fixture>, F_DUPFD, 5) = 5</fixture>']):
            with self.assertRaises(ValueError):
                witness(trace(calls[:7]+extra+calls[7:]),row,path,script)
        with self.assertRaises(ValueError):
            witness(trace(calls[:7]+calls[8:]),row,path,script)
        shared=trace(calls[:7]+['8.000000 clone(child_stack=NULL, flags=CLONE_FILES|CLONE_THREAD) = 12']+calls[7:])
        shared["12"]='9.000000 exit(0) = ?'
        self.assertEqual(witness(shared,row,path,script)["shared_table_tasks"],[11,12])
        shared["12"]='9.000000 flock(3</fixture>, LOCK_UN) = 0'
        with self.assertRaises(ValueError):
            witness(shared,row,path,script)
        shared["12"]='9.000000 close(3</fixture>) = 0'
        with self.assertRaises(ValueError):
            witness(shared,row,path,script)
        del shared["12"]
        with self.assertRaises(ValueError):
            witness(shared,row,path,script)


    def test_verifier_close_in_continuation_thread(self):
        path=Path("/fixture")
        script=Path("/lab/observer.py")
        row={"pid":11,"lease_fd":3,"verifiers":[{"pid":20,"fd":4},{"pid":30,"fd":4}]}
        root=[
            '1.000000 execve("/python", ["/python", "-B", "/lab/observer.py"], []) = 0',
            '2.000000 flock(3</fixture>, LOCK_EX|LOCK_NB) = 0',
            '3.000000 openat(3</fixture>, "anchor.lab", O_RDONLY) = 4</fixture/anchor.lab>',
            '4.000000 openat(3</fixture>, "intent.lab", O_RDONLY) = 4</fixture/intent.lab>',
            '5.000000 openat(3</fixture>, "pack.lab", O_RDONLY) = 4</fixture/pack.lab>',
            '9.000000 close(4</fixture/pack.lab>) = 0',
            '10.000000 openat(3</fixture>, "anchor.lab", O_RDONLY) = 4</fixture/anchor.lab>',
            '11.000000 openat(3</fixture>, "intent.lab", O_RDONLY) = 4</fixture/intent.lab>',
            '12.000000 openat(3</fixture>, "pack.lab", O_RDONLY) = 4</fixture/pack.lab>',
            '16.000000 close(4</fixture/pack.lab>) = 0',
            '17.000000 close(3</fixture>) = 0',
            '18.000000 write(1<pipe:[9]>, "result", 6) = 6',
        ]
        traces={"11":"\n".join(root)}
        for pid,t in ((20,6),(30,13)):
            traces[str(pid)]=f'{t}.000000 execve("/dotnet", ["dotnet", "lab.dll", "pack-observation-fd", "4"], []) = 0\n'+f'{t+1}.000000 clone3({{flags=CLONE_VM|CLONE_FILES|CLONE_THREAD, parent_tid=0x1}} => {{parent_tid=[{pid+1}]}}, 88) = {pid+1}'
            traces[str(pid+1)]=f'{t+2}.000000 close(4</fixture/pack.lab>) = 0'
        self.assertTrue(witness(traces,row,path,script)["continuous"])
        bad=dict(traces)
        bad["21"]='8.000000 close(5</fixture/pack.lab>) = 0'
        with self.assertRaises(ValueError):
            witness(bad,row,path,script)
        bad=dict(traces)
        bad["21"]='19.000000 pread64(4</fixture/pack.lab>, "", 0, 0) = 0'
        with self.assertRaises(ValueError):
            witness(bad,row,path,script)
