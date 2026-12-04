import unittest
import os
import stat
import copy
from pathlib import Path
from integrated_crash_oracle import NAME,PACK_BYTES,STAGES,sha
from pack_process_cut_oracle import CASES,check_cut,logical_capture,project,check_worker_inventory,check_held_after_kill


class ProcessCutsTests(unittest.TestCase):
    def marker(self,boundary,raw):
        if boundary=="Prepared":
            index,after=len(STAGES)-1,True
            state,completed="ExperimentalPackPrepared",STAGES[-1]
        elif boundary=="WriteVerifiedObject:partial":
            index,after=1,False
            state,completed="Running",STAGES[0]
        else:
            stage,edge=boundary.split(":")
            index,after=STAGES.index(stage),edge=="after"
            state,completed="Running",STAGES[index-1] if index else "None"
        def reached(n):
            return index>n or (index==n and after)
        return dict(kind="checkpoint",boundary=boundary,state=state,attempted=STAGES[index],
                    completed=completed,owned=reached(0),writer_closed=reached(3),reader_closed=reached(4),
                    parent_owned=True,parent_close_attempted=reached(5),parent_closed=reached(5),
                    pack_sha256=sha(raw))

    def test_exact_cuts(self):
        raw=bytes(PACK_BYTES)
        for name,actual in zip(CASES,(None,b"",raw[:65536],raw,raw)):
            boundary,_,verdict=CASES[name]
            m=self.marker(boundary,raw)
            self.assertEqual(check_cut(name,m,actual,raw,-9,""),verdict)
            for code,tail in ((0,""),(-9,"ACK\n"),(-15,"")):
                with self.assertRaises(ValueError):
                    check_cut(name,m,actual,raw,code,tail)
            if actual is not None:
                with self.assertRaises(ValueError):
                    check_cut(name,m,actual+b"x",raw,-9,"")

    def test_projection_and_namespace(self):
        path=Path("/private")
        line=f'1.0 openat(3</private>, "{NAME}", O_RDONLY) = 4</private/{NAME}>'
        self.assertEqual(project({"1":line},path)["1"],
                         '1.0 openat(3</private>, "pack.lab", O_RDONLY) = 4</private/pack.lab>')
        for bad in ('1.0 openat(3</private>, "pack.lab", O_RDONLY) = -1 ENOENT',
                    '1.0 close(4</private/pack.lab>) = 0'):
            with self.assertRaises(ValueError):
                project({"1":bad},path)
        with self.assertRaises(ValueError):
            logical_capture(dict(members={"anchor.lab":{},"intent.lab":{},"pack.lab":{}}))


    def test_parked_worker_inventory(self):
        path=Path("/private")
        def row(target,ident,mode,flags,size=0,lock=False):
            info=f"pos:\t0\nflags:\t{flags:o}\nmnt_id:\t62\nino:\t{ident[1]}\n"
            if lock:
                info+="lock:\t1: FLOCK ADVISORY WRITE 99 fc:00:12 0 EOF\n"
            return dict(target=target,inode=ident,mode=mode,size=size,nlink=1,fdinfo=info)
        lease=row(str(path),[1,12],stat.S_IFDIR|0o700,os.O_DIRECTORY|os.O_CLOEXEC,lock=True)
        parent=row(str(path),[1,12],stat.S_IFDIR|0o700,os.O_DIRECTORY|os.O_CLOEXEC)
        for name in CASES:
            candidate=None if name=="before-create" else dict(inode=[1,15],mode=stat.S_IFREG|0o644,
                        nlink=1,size=0 if name=="after-create" else 65536 if name=="partial-write" else PACK_BYTES)
            state=dict(directory=dict(inode=[1,12]),members={"anchor.lab":dict(inode=[1,13]),
                       "intent.lab":dict(inode=[1,14])})
            if candidate is not None:
                state["members"][NAME]=candidate
            inventory={"3":lease}
            if name!="prepared":inventory["5"]=parent
            writer=name in ("after-create","partial-write")
            if writer:inventory["7"]=row(str(path/NAME),[1,15],candidate["mode"],
                                         os.O_WRONLY|os.O_CLOEXEC,candidate["size"])
            result=check_worker_inventory(name,inventory,3,path,state)
            self.assertEqual(result["writer_present"],writer)
            self.assertEqual(result["owner_inode"],0 if candidate is None else 15)
            for bad in (dict(inventory,**{"9":lease}),dict(inventory,**{"9":row(str(path/"anchor.lab"),
                    [1,13],stat.S_IFREG|0o600,os.O_RDONLY|os.O_CLOEXEC)})):
                with self.assertRaises(ValueError):
                    check_worker_inventory(name,bad,3,path,state)
            if writer:
                bad=copy.deepcopy(inventory);bad["7"]["inode"]=[1,16]
                with self.assertRaises(ValueError):
                    check_worker_inventory(name,bad,3,path,state)
                with self.assertRaises(ValueError):
                    check_worker_inventory(name,dict((k,v) for k,v in inventory.items() if k!="7"),3,path,state)
            else:
                bad=dict(inventory,**{"7":row(str(path/NAME),[1,15],stat.S_IFREG|0o644,
                                               os.O_WRONLY|os.O_CLOEXEC,0)})
                with self.assertRaises(ValueError):
                    check_worker_inventory(name,bad,3,path,state)
        self.assertTrue(check_held_after_kill(lease["fdinfo"],lease["fdinfo"],12))
        with self.assertRaises(ValueError):
            check_held_after_kill(lease["fdinfo"],lease["fdinfo"].split("lock:")[0],12)
