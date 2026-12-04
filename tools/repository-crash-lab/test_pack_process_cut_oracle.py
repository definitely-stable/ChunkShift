import unittest
from pathlib import Path
from integrated_crash_oracle import NAME,PACK_BYTES,STAGES,sha
from pack_process_cut_oracle import CASES,check_cut,logical_capture,project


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
