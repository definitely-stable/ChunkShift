from dataclasses import asdict, replace
from pathlib import Path
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from external_anchor import Record, ZERO, record_digest
from anchor_service import (initialize, operate, request_shape, permitted, receive, reply_body)
from intent_model import InvalidIntent
from checkpoint_provider import wire


class AnchorServiceTests(unittest.TestCase):
    def setUp(self):
        self.old = Record("11"*32,"22"*32,"33"*32,"44"*32,1,1,"55"*32,ZERO)
        self.new = replace(self.old,generation=2,fence=2,commitment="66"*32,
                           previous=record_digest(self.old))
        self.base = dict(slot="case-0-race",challenge="77"*32)
        self.genesis = dict(self.base,op="genesis",record=asdict(self.old))
        self.read = dict(self.base,op="read")
        self.cas = dict(self.base,op="advance",expected=record_digest(self.old),record=asdict(self.new))

    def test_request(self):
        for req in (self.genesis,self.read,self.cas):
            self.assertEqual(request_shape(req),req)
        for req in (dict(self.read,extra=1),dict(self.read,slot="../db"),
                    dict(self.read,challenge=ZERO),dict(self.cas,expected=1),
                    dict(self.cas,record=dict(asdict(self.new),fence=True))):
            with self.assertRaises(InvalidIntent):
                request_shape(req)

    def test_roles(self):
        for role, allowed in (("owner",("read","genesis")),("writer-a",("read","advance")),
                              ("writer-b",("read","advance")),("reader",("read",)),
                              ("foreign",()),("unknown",())):
            self.assertEqual(tuple(op for op in ("read","genesis","advance") if permitted(role,op)),allowed)

    def test_transaction(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=Path(tmp)/"db"
            initialize(db)
            self.assertEqual(operate(db,"reader",self.read)[:2],("missing",None))
            self.assertEqual(operate(db,"reader",self.genesis),("denied",None,None))
            self.assertEqual(operate(db,"owner",self.genesis)[:2],("ok",self.old))
            self.assertEqual(operate(db,"owner",self.genesis),("conflict",None,None))
            self.assertEqual(operate(db,"owner",self.cas),("denied",None,None))
            self.assertEqual(operate(db,"writer-a",dict(self.cas,record=asdict(
                replace(self.new,cluster="88"*32)))),("invalid",None,None))
            fork=replace(self.new,commitment="99"*32)
            barrier=Barrier(2)
            def compete(role,req):
                barrier.wait(timeout=5)
                return operate(db,role,req)
            with ThreadPoolExecutor(max_workers=2) as pool:
                a=pool.submit(compete,"writer-a",self.cas)
                b=pool.submit(compete,"writer-b",dict(self.cas,record=asdict(fork)))
                results=[a.result(),b.result()]
            self.assertEqual(sorted(r[0] for r in results),["conflict","ok"])
            winner=next(r[1] for r in results if r[0]=="ok")
            self.assertEqual(operate(db,"reader",self.read),("ok",winner,None))
            self.assertEqual(operate(db,"writer-b",self.cas),("conflict",None,None))

    def test_binding_and_framing(self):
        body=reply_body(self.read,"88"*32,"ok",self.old)
        self.assertNotEqual(body["request_sha256"],
            reply_body(dict(self.read,slot="case-0-lost"),"88"*32,"ok",self.old)["request_sha256"])
        class Socket:
            def __init__(self,data):
                self.data=data
            def recv(self,n):
                part,self.data=self.data[:min(n,2)],self.data[min(n,2):]
                return part
        raw=wire(self.read)
        frame=len(raw).to_bytes(4,"big")+raw
        self.assertEqual(receive(Socket(frame)),self.read)
        self.assertIsNone(receive(Socket(b""),True))
        for bad in (b"\0",frame[:-1],b"\0"*4,(4097).to_bytes(4,"big")):
            with self.assertRaises(InvalidIntent):
                receive(Socket(bad),True)


if __name__=="__main__":
    unittest.main()
