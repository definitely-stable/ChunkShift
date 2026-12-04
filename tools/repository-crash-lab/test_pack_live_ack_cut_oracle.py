import copy
import ast
import unittest
import os
import stat
from pathlib import Path
from integrated_crash_oracle import NAME,sha
from pack_live_ack_cut_oracle import CASES,expected_images,cut_state,COUNTS,check_controller_inventory,selected_cut


class LiveCutTests(unittest.TestCase):
    def test_exact_images_and_ack_indistinguishability(self):
        ledger=bytes(range(192))*2;anchors=[bytes([i])*160 for i in range(3)];raw=bytes(65850)
        self.assertEqual(expected_images("before-ack",ledger,anchors,raw),
                         expected_images("after-ack",ledger,anchors,raw))
        def state(images,ino):
            return dict(directory=dict(inode=[1,2]),peer=None,peer_name=None,members={
                n:dict(inode=[1,3 if n=="intent.lab" else 4 if n==NAME else ino],mode=0o100600,
                       nlink=1,size=len(v),sha256=sha(v)) for n,v in images.items()})
        base=state(expected_images("before-append",ledger,anchors,raw),5)
        for cut in CASES:
            images=expected_images(cut,ledger,anchors,raw)
            st=state(images,5 if COUNTS[cut][0]==1 else 6)
            states={"prepared-return":base,"ack":st}
            cut_state(cut,st,states,ledger,anchors,raw,[1,2],images)
            bad=copy.deepcopy(st);bad["members"][NAME]["inode"]=[1,999]
            with self.assertRaises(ValueError):
                cut_state(cut,bad,states,ledger,anchors,raw,[1,2],images)
            bad=copy.deepcopy(images);bad["intent.lab"]+=b"x"
            with self.assertRaises(ValueError):
                cut_state(cut,st,states,ledger,anchors,raw,[1,2],bad)
            if cut=="ledger-ahead":
                bad=copy.deepcopy(st);bad["members"]["anchor.lab"]["inode"]=[1,99]
                with self.assertRaises(ValueError):
                    cut_state(cut,bad,states,ledger,anchors,raw,[1,2],images)


    def test_controller_inventory(self):
        path=Path("/fixture")
        def row(flags,locked=False):
            info=f"pos:\t0\nflags:\t{flags:o}\nmnt_id:\t7\nino:\t2\n"
            if locked:info+="lock:\t1: FLOCK ADVISORY WRITE 11 00:01:2 0 EOF\n"
            return dict(target=str(path),inode=[1,2],mode=stat.S_IFDIR|0o700,
                        size=4096,nlink=2,fdinfo=info)
        lease=row(os.O_DIRECTORY|os.O_CLOEXEC,True)
        parent=row(os.O_DIRECTORY|os.O_CLOEXEC)
        state={"directory":{"inode":[1,2]},"members":{}}
        marker=dict(lease_fd=3,parent_fd=4)
        self.assertEqual(check_controller_inventory(marker,{"3":lease,"4":parent},path,state),7)
        self.assertEqual(check_controller_inventory(dict(marker,parent_fd=None),{"3":lease},path,state),7)
        for bad in ({"3":lease},{"3":lease,"4":lease},{"3":lease,"4":parent,"5":parent},
                    {"3":lease,"4":row(os.O_DIRECTORY)}):
            with self.assertRaises(ValueError):
                check_controller_inventory(marker,bad,path,state)


    def test_selected_cut_and_controller_binding(self):
        for suite in ("sha256","blake3"):
            self.assertIsNone(selected_cut(suite+"-live-ack"))
            for cut in CASES:
                self.assertEqual(selected_cut(suite+"-"+cut),cut)
        for invalid in ("sha256-prepared","foreign-before-append","sha256",None):
            with self.assertRaises(ValueError):
                selected_cut(invalid)
        # Regression guard on the actual controller, not an imitation loop:
        # only one binding of the selected cut is permitted. Preparation
        # checkpoint names have an independent binding.
        source=Path(__file__).with_name("integrated_pack_live_ack_controller.py").read_text()
        main=next(n for n in ast.parse(source).body
                  if isinstance(n,ast.FunctionDef) and n.name=="main")
        stores=[n for n in ast.walk(main) if isinstance(n,ast.Name)
                and isinstance(n.ctx,ast.Store) and n.id=="requested_cut"]
        self.assertEqual(len(stores),1)
        selection=next(n for n in main.body if isinstance(n,ast.Assign)
                       and any(isinstance(t,ast.Name) and t.id=="requested_cut" for t in n.targets))
        self.assertEqual(ast.unparse(selection.value),"selected_cut(mode)")
        self.assertEqual(len([n for n in ast.walk(main) if isinstance(n,ast.Name)
                         and isinstance(n.ctx,ast.Store) and n.id=="preparation_boundary"]),1)
        self.assertFalse(any(isinstance(n,ast.Name) and isinstance(n.ctx,ast.Store)
                             and n.id=="cut" for n in ast.walk(main)))
        self.assertEqual(len([n for n in ast.walk(main) if isinstance(n,ast.Name)
                         and isinstance(n.ctx,ast.Load) and n.id=="requested_cut"]),3)
