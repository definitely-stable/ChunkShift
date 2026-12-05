"""Pure negative controls for process-cut syscall oracle and state framing."""
import tempfile
from pathlib import Path
import unittest
from durable_trust_process_worker import decode_source,decode_witness,encode_source
from durable_trust import Stored
from intent_model import InvalidIntent
from run_durable_trust_process import trace_barriers,CASES

class DurableTrustProcessTests(unittest.TestCase):
    def test_inventory(self):
        self.assertEqual(len(CASES),12)
        self.assertEqual(sum(v[3] for v in CASES.values()),5)

    def test_source_parse(self):
        self.assertEqual(decode_source(encode_source(Stored(1,b""))),Stored(1,b""))
        for bad in (None,b"",b"corrupt",b'{"generation":true,"history":""}',
                    b'{"generation":1,"history":"AB"}',b'{"generation":0,"history":""}'):
            with self.subTest(bad=bad),self.assertRaises(InvalidIntent):
                decode_source(bad)
        with self.assertRaises(InvalidIntent):
            decode_witness(b'{}')

    def test_trace_oracle_refuses_omitted_reordered_duplicate_barriers(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            trace=root/"trace"
            lines=[f'write(3<{root}/state.tmp>, "abc", 3) = 3',
                   f'fsync(3<{root}/state.tmp>) = 0',
                   f'renameat(4<{root}>, "state.tmp", 4<{root}>, "state.json") = 0',
                   f'fsync(4<{root}>) = 0']
            def set_lines(rows):
                trace.write_text("\n".join(rows)+"\n",encoding="utf-8")
            set_lines(lines)
            self.assertEqual(trace_barriers(trace,root,True)["directory_syncs"],1)
            for i in range(len(lines)):
                set_lines(lines[:i]+lines[i+1:])
                with self.assertRaises(InvalidIntent):
                    trace_barriers(trace,root,True)
            set_lines([lines[0],lines[2],lines[1],lines[3]])
            with self.assertRaises(InvalidIntent):
                trace_barriers(trace,root,True)
            set_lines(lines+[lines[-1]])
            with self.assertRaises(InvalidIntent):
                trace_barriers(trace,root,True)
            set_lines([])
            self.assertEqual(trace_barriers(trace,root,False)["writes"],0)
