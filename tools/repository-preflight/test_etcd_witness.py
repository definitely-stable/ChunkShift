from dataclasses import replace
import unittest
from etcd_witness import (Client,Snapshot,decode,decode_seal,header,seal,b64)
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
