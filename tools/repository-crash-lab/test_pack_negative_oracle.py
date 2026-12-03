import json
import unittest
from pathlib import Path
from pack_negative_oracle import ERRORS,verdict_check,refusal_trace,check_provenance


class PackNegativeOracleTests(unittest.TestCase):
    def test_exact_refusal_and_no_output(self):
        for name,msg in ERRORS.items():
            args=[name,1,"","Traceback:\n  in read_pack\n  in verify_fd\nValueError: actual Pack verifier failed\n",
                  "","System.IO.InvalidDataException: "+msg+"\n   at RawPackReader.VerifyAsync()\n",[]]
            self.assertEqual(verdict_check(*args),"REFUSED")
            for i,bad in ((1,0),(2,"{}"),(3,"other failure"),(4,"{}"),
                          (5,"System.IO.InvalidDataException: wrong\n"),(6,["snapshot.bin"])):
                changed=args.copy();changed[i]=bad
                with self.assertRaises(ValueError):
                    verdict_check(*changed)

    def test_valid_mismatch_cannot_be_promoted(self):
        row=dict(pair="EXACT_OBSERVED_ONLY",verdict="PACK_MISMATCH",authority="NONE",
                 stable_twice=True,lease_closed=True,owned=True,verifiers=[{},{}])
        self.assertEqual(verdict_check("wrong-digest",0,json.dumps(row),"","","",["snapshot"]), "PACK_MISMATCH")
        for k,bad in (("verdict","PREPARED_PACK_EXACT_REVIEW"),("authority","ADOPT"),
                      ("stable_twice",False),("lease_closed",False),("owned",False),("verifiers",[])):
            with self.assertRaises(ValueError):
                verdict_check("wrong-digest",0,json.dumps(dict(row,**{k:bad})),"","","",["snapshot"])

    def test_refusal_trace(self):
        path=Path("/fixture")
        script=Path("/lab/observer.py")
        root=[
            '1.000000 execve("/python", ["/python", "/lab/observer.py"], []) = 0',
            '2.000000 flock(3</fixture>, LOCK_EX|LOCK_NB) = 0',
            '3.000000 openat(3</fixture>, "anchor.lab", O_RDONLY) = 4</fixture/anchor.lab>',
            '4.000000 close(4</fixture/anchor.lab>) = 0',
            '5.000000 openat(3</fixture>, "intent.lab", O_RDONLY) = 4</fixture/intent.lab>',
            '6.000000 close(4</fixture/intent.lab>) = 0',
            '7.000000 openat(3</fixture>, "pack.lab", O_RDONLY) = 4</fixture/pack.lab>',
            '12.000000 close(4</fixture/pack.lab>) = 0',
            '13.000000 close(3</fixture>) = 0',
            '14.000000 exit_group(1)         = ?',
        ]
        child=[
            '8.000000 execve("/dotnet", ["dotnet", "lab.dll", "pack-observation-fd", "4"], []) = 0',
            '9.000000 pread64(4</fixture/pack.lab>, "data", 4, 0) = 4',
            '10.000000 close(4</fixture/pack.lab>) = 0',
            '11.000000 exit_group(1)         = ?',
        ]
        marker=dict(pid=20,fd=4)
        def traces(r=root,c=child):return {"11":"\n".join(r),"20":"\n".join(c)}
        self.assertTrue(refusal_trace(traces(),path,script,marker)["continuous"])
        for r,c in (
            (root[:7]+['7.500000 flock(3</fixture>, LOCK_UN) = 0']+root[7:],child),
            (root[:7]+['11.500000 read(4</fixture/pack.lab>, "", 0) = 0']+root[7:],child),
            (root[:8]+['12.500000 openat(3</fixture>, "anchor.lab", O_RDONLY) = 4</fixture/anchor.lab>']+root[8:],child),
            (root,child[:2]+child[3:]),
            (root,child[:3]+['11.000000 exit_group(0)         = ?']),
            (root[:9]+['14.000000 exit_group(0)         = ?'],child),
            (root,child[:1]+['8.500000 openat(AT_FDCWD, "/fixture/pack.lab", O_RDONLY) = 5</fixture/pack.lab>']+child[1:]),
        ):
            with self.assertRaises(ValueError):
                refusal_trace(traces(r,c),path,script,marker)
