import tempfile
from pathlib import Path
import unittest

from stateful_witness import Policy, decode_request, wire, connect


class StatefulWitnessTests(unittest.TestCase):
    def test_strict_request(self):
        read=dict(op="read",challenge="12"*32)
        self.assertEqual(decode_request(wire(read)),read)
        for raw in (wire(read)+b" ",b'{"op":"read","op":"read","challenge":"'+b"12"*32+b'"}',
                    wire(dict(read,extra=0)),wire(dict(read,challenge="00"*32)),b" "*4097):
            with self.assertRaises(ValueError):
                decode_request(raw)

    def test_strict_revision(self):
        cp=dict(scope="11"*32,size=1,root="22"*32)
        req=dict(op="admit",challenge="33"*32,expected=cp,revision=0,candidate={},proof=[])
        self.assertEqual(decode_request(wire(req)),req)
        for value in (True,0.0,-1,128):
            with self.assertRaises(ValueError):
                decode_request(wire(dict(req,revision=value)))

    def test_distinct_pins_and_missing_db(self):
        with self.assertRaises(ValueError):
            Policy("11"*32,"22"*32,"22"*32)
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"missing.db"
            with self.assertRaises(__import__("sqlite3").OperationalError):
                connect(path)
            self.assertFalse(path.exists())


if __name__=="__main__":
    unittest.main()
