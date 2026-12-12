import tempfile
from pathlib import Path
import unittest

import protected_ref_sqlite as backend
from protected_ref_plan import req


class ProtectedRefTests(unittest.TestCase):
    def test_strict_admission(self):
        a=req()
        for changed in (dict(a,epoch=True),dict(a,epoch=1.0),dict(a,expected_revision=False),
                        dict(a,expected_revision=0.0),dict(a,scope="wrong"),dict(a,op=[]),
                        dict(a,extra=1),None):
            self.assertEqual(backend.operate("nonexistent.db",dict(mode="normal",arg=changed)),
                             dict(status="DENIED",sqlite_error=None,error_stage=None,config=None))
        for raw in (b'{"arg":1,"arg":2,"mode":"normal"}',b'{"mode":"normal", "arg":1}',b'x'*4097):
            with self.assertRaises(ValueError):
                backend.decode(raw)

    def test_no_implicit_creation_or_reset(self):
        with tempfile.TemporaryDirectory() as work:
            path=Path(work)/"state.db"
            result=backend.operate(path,dict(mode="activate",arg="A"))
            self.assertEqual(result["status"],"UNKNOWN")
            self.assertIsNotNone(result["sqlite_error"])
            self.assertEqual(result["error_stage"],"connect")
            self.assertFalse(path.exists())
            backend.initialize(path)
            before=path.read_bytes()
            with self.assertRaises(FileExistsError):
                backend.initialize(path)
            self.assertEqual(path.read_bytes(),before)

    def test_held_transaction_is_unknown_not_conflict(self):
        with tempfile.TemporaryDirectory() as work:
            path=Path(work)/"state.db"
            backend.initialize(path)
            lock,_=backend.connect(path)
            try:
                lock.execute("BEGIN IMMEDIATE")
                result=backend.operate(path,dict(mode="activate",arg="A"),timeout_ms=0)
                self.assertEqual((result["status"],result["sqlite_error"],result["error_stage"]),
                                 ("UNKNOWN","SQLITE_BUSY","begin"))
                lock.execute("ROLLBACK")
            finally:
                lock.close()

    def test_modes_and_reconciliation_do_not_write(self):
        with tempfile.TemporaryDirectory() as work:
            path=Path(work)/"state.db"
            backend.initialize(path)
            for mode,arg,expected in (("activate","A","ACTIVATED"),("prepare","gA","PREPARED"),
                                      ("normal",req(),"MODEL_COMMITTED")):
                self.assertEqual(backend.operate(path,dict(mode=mode,arg=arg))["status"],expected)
            before=path.read_bytes()
            for arg,status in ((req(),"HISTORICAL_COMMIT"),(req(owner="B"),"BINDING_CONFLICT"),
                               (req(op="opB"),"UNKNOWN")):
                reply=backend.operate(path,dict(mode="reconcile",arg=arg))
                self.assertEqual(reply["status"],status)
                self.assertEqual(reply["config"]["query_only"],1)
                self.assertEqual(path.read_bytes(),before)


if __name__=="__main__":
    unittest.main()
