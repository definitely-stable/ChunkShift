import unittest
from copy import deepcopy
from integrated_crash_oracle import sha
from pack_observation_oracle import CASES,MODES,verify,verifier_receipt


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
