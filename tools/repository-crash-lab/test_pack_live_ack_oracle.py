import copy
import stat
import unittest
from pathlib import Path
from integrated_crash_oracle import NAME,sha
from pack_live_ack_oracle import STAGES,stage_images,stage_check,verify_history,root_lease


class LiveAckTests(unittest.TestCase):
    def test_exact_stages(self):
        ledger=bytes(384);anchors=[bytes([i])*160 for i in range(3)];raw=bytes(65850)
        states={}
        for stage in STAGES:
            images=stage_images(stage,ledger,anchors,raw)
            state=dict(directory=dict(inode=[1,2]),peer=None,peer_name=None,members={
                n:dict(inode=[1,3 if n=="intent.lab" else 4 if n==NAME else 10+STAGES.index(stage)],
                       mode=stat.S_IFREG|0o600,nlink=1,size=len(v),sha256=sha(v)) for n,v in images.items()})
            stage_check(state,images,images,[1,2]);states[stage]=state
            if images:
                bad=copy.deepcopy(state);bad["members"][next(iter(images))]["sha256"]="bad"
                with self.assertRaises(ValueError):stage_check(bad,images,images,[1,2])
        for stage in ("created","prepared-park","prepared-return"):
            for n in ("anchor.lab","intent.lab"):states[stage]["members"][n]=states["intent"]["members"][n]
        states["released"]=copy.deepcopy(states["ack"])
        steps=["OPEN_PARENT","CHECK_CURRENT","CREATE_TEMP","WRITE_TEMP","FLUSH_TEMP","CLOSE_TEMP","VERIFY_TEMP",
               "RECHECK_CURRENT","INSTALL_EXCLUSIVE","FLUSH_PARENT","VERIFY_CURRENT","VERIFY_LEDGER","CLOSE_PARENT","RETURN_ACK"]
        history=[];receipts=[]
        for n,s in enumerate(("bootstrap","intent","ack")):
            history.append(dict(count=n,steps=steps if n==0 else [x if x!="INSTALL_EXCLUSIVE" else "REPLACE_CURRENT" for x in steps],
                 sha256=sha(anchors[n]),inode=states[s]["members"]["anchor.lab"]["inode"]))
            receipts.append(dict(command="create" if n==0 else f"append-{n}",pid=20,count=n,state="Observed",
                observed_bytes=n*192,owned=True,writer_closed=True,reader_closed=True,parent_closed=True,sha256=sha(ledger[:192*n])))
        verify_history(history,receipts,states,ledger,anchors,20)
        bad=copy.deepcopy(history);bad[2]["steps"].pop()
        with self.assertRaises(ValueError):verify_history(bad,receipts,states,ledger,anchors,20)
        with self.assertRaises(ValueError):verify_history(history,receipts[:2],states,ledger,anchors,20)
        bad=copy.deepcopy(states);bad["prepared-return"]["members"][NAME]["inode"]=[1,999]
        with self.assertRaises(ValueError):verify_history(history,receipts,bad,ledger,anchors,20)

    def test_root_lease(self):
        root='1.0 openat(3</outer>, "private", O_RDONLY|O_DIRECTORY|O_CLOEXEC) = 4</outer/private>\n'
        root+='2.0 flock(4</outer/private>, LOCK_EX|LOCK_NB) = 0\n'
        root+='3.0 close(4</outer/private>) = 0'
        self.assertTrue(root_lease(root,Path("/outer/private"),4)["continuous"])
        for bad in (root.replace("LOCK_EX|LOCK_NB","LOCK_UN"),
                    root.replace("3.0 close","2.5 dup(4</outer/private>) = 9</outer/private>\n3.0 close"),
                    root.replace("close(4</outer/private>) = 0","close(4</outer/private>) = -1 EIO")):
            with self.assertRaises(ValueError):root_lease(bad,Path("/outer/private"),4)
