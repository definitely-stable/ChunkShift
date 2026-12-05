import copy
from dataclasses import replace
import pickle
import unittest

from checkpoint_provider import (HostAuthority, Reader, ProviderSession,
                                 parse, wire)
from checkpoint_provider_corpus import histories
from intent_model import InvalidIntent
from recovery_proposal_corpus import FLOOR, LEASE, REVISION, fresh, requested, seeds, setup


class CheckpointProviderTests(unittest.TestCase):
    def fixture(self):
        c = next(seeds())
        _, sample = setup(c)
        older, current, newer = histories(c, sample)
        host = HostAuthority(sample.identity, sample.binding, sample.suite, "aa"*32, current)
        return c, sample, older, current, newer, host

    def reader(self, sample, transport, floor=1):
        return Reader(transport, identity=sample.identity, binding=sample.binding,
                      suite=sample.suite, epoch="aa"*32, floor=floor)

    def test_strict_append_only_host(self):
        c,s,older,current,newer,host = self.fixture()
        before = host.version
        for expected, history in ((0,newer),(1,older),(1,current),(1,current+b"bad"),
                                  (True,newer),(1,b"bad"+newer)):
            with self.subTest(expected=expected), self.assertRaises(InvalidIntent):
                host.advance(expected,history)
            self.assertEqual(host.version,before)
        self.assertEqual(host.advance(1,newer).generation,2)
        with self.assertRaises(InvalidIntent):
            host.advance(1,newer)
        self.assertEqual(host.version.generation,2)

    def test_read_validation_mutations(self):
        c,s,older,current,newer,host = self.fixture()
        for field,value in (("challenge","00"*32),("epoch","bb"*32),("generation",True),
                            ("generation",0),("generation",-1),("generation",1<<64)):
            def bad(raw):
                reply=parse(host.read(raw))
                reply[field]=value
                return wire(reply)
            r=self.reader(s,bad)
            with self.subTest(field=field,value=value), self.assertRaises(InvalidIntent):
                r.read()
            with self.assertRaises(InvalidIntent):
                r.read()
        for field,value in (("repository","ff"*32),("ledger","ff"*32),
                            ("suite",3-s.suite),("tip","xyz"),("count",True)):
            def bad(raw):
                reply=parse(host.read(raw))
                reply["checkpoint"][field]=value
                return wire(reply)
            with self.subTest(field=field), self.assertRaises(InvalidIntent):
                self.reader(s,bad).read()
        for payload in (b"",b"{}",b'{"op":"a","op":"b"}',b" "*4097,b"\xff",b"[]"):
            with self.assertRaises(InvalidIntent):
                self.reader(s,lambda raw: payload).read()

    def test_watermark_and_equivocation(self):
        c,s,older,current,newer,host = self.fixture()
        for mutation in ("same-generation-tip","higher-generation-same-count","regression"):
            n=0
            def transport(raw):
                nonlocal n
                n+=1
                reply=parse(host.read(raw))
                if n==1 and mutation=="regression":
                    reply["generation"]=2
                if n==2 and mutation=="same-generation-tip":
                    reply["checkpoint"]["tip"]="ee"*32
                if n==2 and mutation=="higher-generation-same-count":
                    reply["generation"]=2
                return wire(reply)
            reader=self.reader(s,transport)
            reader.read()
            with self.subTest(mutation=mutation), self.assertRaises(InvalidIntent):
                reader.read()

    def test_session_brackets_and_noncopyable(self):
        c,s,older,current,newer,host=self.fixture()
        for obj in (self.reader(s,host.read),):
            for op in (copy.copy,copy.deepcopy,pickle.dumps):
                with self.assertRaises(InvalidIntent):
                    op(obj)
        reader=self.reader(s,host.read)
        session=ProviderSession(reader,lease_id=LEASE,revision=REVISION,ordinal_floor=FLOOR)
        token=session.issue(s,requested(c))
        for op in (copy.copy,copy.deepcopy,pickle.dumps):
            with self.assertRaises(InvalidIntent):
                op(session)
        with self.assertRaises(InvalidIntent):
            session.__init__(reader,lease_id=LEASE,revision=REVISION,ordinal_floor=FLOOR)
        receipt=session.consume(token,fresh(s),requested(c))
        self.assertEqual((receipt.authority,receipt.ack_status),("NONE","UNKNOWN"))
        with self.assertRaises(InvalidIntent):
            session.consume(token,fresh(s),requested(c))
        with self.assertRaises(InvalidIntent):
            reader.read()

    def test_reader_channel_is_not_authority(self):
        c,s,older,current,newer,host=self.fixture()
        with self.assertRaises(InvalidIntent):
            host.read(wire(dict(op="advance",expected=1,history=newer.hex())))
        self.assertEqual(host.version.generation,1)
