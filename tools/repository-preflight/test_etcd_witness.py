from dataclasses import replace
import json
import signal
import unittest
from etcd_witness import (Client,Snapshot,decode,decode_seal,header,seal,b64,verify_shutdown)
from durable_trust import Witness
from intent_model import InvalidIntent

KEY="/chunkshift-lab/"+"ab"*16+"/0/main"
W=Witness("a3"*32,1,"bc"*32)
H=dict(cluster_id="7",member_id="8",revision="3",raft_term="2")


class Transport:
    def __init__(self,reply):
        self.reply=reply
        self.calls=[]
    def request(self,path,body):
        self.calls.append((path,body))
        return self.reply


class EtcdWitnessTests(unittest.TestCase):
    def test_range_shape(self):
        kv=dict(key=b64(KEY.encode()),value=seal(W),create_revision="2",mod_revision="3",version="2")
        reply=dict(header=H,kvs=[kv],count="1")
        self.assertEqual(Client(Transport(reply),7).read(KEY),Snapshot(KEY,W,3,2,2))
        for mutation in (dict(key="bad"),dict(lease="1"),dict(mod_revision="4"),
                         dict(value="!!!!"),dict(version="0")):
            with self.assertRaises(InvalidIntent):
                Client(Transport(dict(reply,kvs=[dict(kv,**mutation)])),7).read(KEY)
        with self.assertRaises(InvalidIntent):
            Client(Transport(reply),9).read(KEY)

    def test_transaction_predicates(self):
        t=Transport(dict(header=H,succeeded=False))
        c=Client(t,7)
        self.assertFalse(c.cas(Snapshot(KEY,W,2,2,1),replace(W,generation=2)))
        body=t.calls[0][1]
        self.assertEqual([x["target"] for x in body["compare"]],["MOD","VALUE"])
        self.assertEqual(body["compare"][0]["mod_revision"],"2")
        self.assertEqual(body["compare"][1]["value"],seal(W))
        self.assertEqual(body["failure"],[])
        with self.assertRaises(InvalidIntent):
            c.cas(Snapshot(KEY,W,2,2,1),W)
        self.assertEqual(len(t.calls),1)

    def test_parse_negative(self):
        for raw in (b"",b"[]",b'{"header":1,"header":2}',b" "*65537):
            with self.assertRaises(InvalidIntent):
                decode(raw)
        for value in ("0","01",True,7,str(1<<64)):
            with self.assertRaises(InvalidIntent):
                header(dict(H,cluster_id=value))
        self.assertEqual(decode_seal(seal(W)),W)


    def test_exact_unix_shutdown_contract(self):
        directory="/private/lab/data"
        rows=[dict(level="info",msg="received signal; shutting down",signal="terminated"),
              dict(level="info",msg="closing etcd server",name="witness",**{"data-dir":directory}),
              dict(level="error",msg="setting up serving from embedded etcd failed.",
                   error="http: Server closed"),
              dict(level="info",msg="closed etcd server",name="witness",**{"data-dir":directory})]
        def raw(items):
            return b"".join(json.dumps(row).encode("ascii")+b"\n" for row in items)
        good=raw(rows)
        self.assertEqual(verify_shutdown(good,-signal.SIGTERM,directory),
                         dict(signal="SIGTERM",close_started=True,close_completed=True))
        # These are archived Linux subprocess return codes, not signals
        # sent on the host running this portable parser test. Windows has
        # no signal.SIGKILL; preserve the exact Linux negative control.
        for code in (0,1,-9,128+signal.SIGTERM,True):
            with self.subTest(code=code),self.assertRaises(InvalidIntent):
                verify_shutdown(good,code,directory)
        for bad in (rows[1:],rows[:-1],rows+[rows[-1]],
                    [rows[0],rows[-1],rows[1]],
                    [dict(rows[0],signal="interrupt"),*rows[1:]],
                    [*rows[:-1],dict(rows[-1],**{"data-dir":"/foreign"})],
                    [*rows[:-1],dict(level="fatal",msg="bad"),rows[-1]]):
            with self.subTest(bad=bad),self.assertRaises(InvalidIntent):
                verify_shutdown(raw(bad),-signal.SIGTERM,directory)
        for bad in (b"",b"not json",b"[]" ):
            with self.assertRaises(InvalidIntent):
                verify_shutdown(bad,-signal.SIGTERM,directory)
