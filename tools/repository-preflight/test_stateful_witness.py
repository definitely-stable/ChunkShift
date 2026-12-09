import tempfile
from pathlib import Path
import subprocess
import unittest

from external_anchor import signature
from intent_model import InvalidIntent
from quorum_witness import fingerprint
from transparency_verifier import Checkpoint, as_wire
from stateful_witness import (Policy, decode_request, wire, connect, receipt_body,
                              check_receipt, WITNESS)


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

    def test_receipt_binding(self):
        # Synthetic receipt fixture, not an admission or persistence claim.
        # Verify the full body and the pinned signer independently.
        with tempfile.TemporaryDirectory() as temp:
            folder=Path(temp)
            for name in ("log","witness"):
                subprocess.run(["openssl","genpkey","-algorithm","ED25519","-out",
                                str(folder/(name+".key"))],check=True,capture_output=True,timeout=10)
                subprocess.run(["openssl","pkey","-in",str(folder/(name+".key")),
                                "-pubout","-out",str(folder/(name+".pub"))],
                               check=True,capture_output=True,timeout=10)
            policy=Policy("11"*32,fingerprint(folder/"log.pub"),fingerprint(folder/"witness.pub"))
            checkpoint=Checkpoint(policy.scope,3,bytes.fromhex("22"*32))
            state=dict(checkpoint=as_wire(checkpoint),revision=1)
            raw=wire(dict(op="read",challenge="33"*32))
            body=receipt_body(policy,raw,"read",checkpoint,1)
            def signed(value,key="witness"):
                return dict(body=value,signature=signature(folder/(key+".key"),
                            WITNESS+wire(value)).hex())
            response=signed(body)
            check_receipt(policy,folder/"witness.pub",raw,response,state,"read")
            with self.assertRaises(ValueError):
                check_receipt(policy,folder/"witness.pub",wire(dict(op="read",challenge="44"*32)),
                              response,state,"read")
            for changed in (dict(body,revision=True),dict(body,revision=1.0),
                            dict(body,status="admitted"),dict(body,request_sha256="00"*32)):
                with self.assertRaises(ValueError):
                    check_receipt(policy,folder/"witness.pub",raw,signed(changed),state,"read")
            with self.assertRaises((ValueError,InvalidIntent)):
                check_receipt(policy,folder/"witness.pub",raw,signed(body,"log"),state,"read")
            with self.assertRaises((ValueError,InvalidIntent)):
                check_receipt(policy,folder/"log.pub",raw,response,state,"read")


if __name__=="__main__":
    unittest.main()
