import tempfile
import unittest
from pathlib import Path
from ledger_process_termination_oracle import CASES,expected,checkpoint,fixture,observe,diagnostic,verify_image
from integrated_crash_oracle import sha


class LedgerProcessTerminationOracleTests(unittest.TestCase):
    def test_locked_matrix(self):
        sizes=[expected(b)[1] for b in CASES]
        self.assertEqual(len(set(CASES)),27)
        self.assertEqual(sizes,[None]+[0]*7+[0]*3+[192]*6+[192]*3+[384]*6+[384])
        for b in CASES:
            fields,size=expected(b)
            data=fixture()
            row=dict(fields,pid=123,path="/private/intent.lab",fixture_sha256=sha(data))
            self.assertEqual(checkpoint(row,b,Path("/private/intent.lab"),123,data),size)
            for key in ("pid","observed_bytes","completed","owned","parent_closed","boundary"):
                invalid=dict(row)
                invalid[key]="bad"
                with self.subTest(b=b,key=key),self.assertRaises(ValueError):
                    checkpoint(invalid,b,Path("/private/intent.lab"),123,data)

    def test_images(self):
        data=fixture()
        for size in (None,0,192,384):
            actual=None if size is None else data[:size]
            row=diagnostic(actual)
            verify_image(actual,size,data,row)
            with self.assertRaises(ValueError):
                verify_image(actual,size,data,dict(row,authority="TRUSTED"))
        for bad,size in ((data,192),(data[:191],192),(None,0),(b"",None)):
            with self.assertRaises(ValueError):
                verify_image(bad,size,data,diagnostic(bad))

    def test_bounded_read(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/"intent.lab"
            self.assertIsNone(observe(path))
            path.write_bytes(b"")
            self.assertEqual(observe(path),b"")
            path.write_bytes(fixture())
            self.assertEqual(observe(path),fixture())
            path.write_bytes(bytes(385))
            with self.assertRaises(ValueError):
                observe(path)
            link=Path(root)/"link"
            link.symlink_to(path)
            with self.assertRaises(OSError):
                observe(link)
