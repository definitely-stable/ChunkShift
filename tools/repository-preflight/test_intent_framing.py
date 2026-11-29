import hashlib
import struct
import unittest

from intent_model import Binding, InvalidIntent, Kind, Observation, Record, Verdict
from intent_framing import (Anchor, FRAME_BYTES, MAX_BYTES, MAX_LENGTH, MAX_RECORDS,
                            ScanState, encode_frame, encode_history, genesis, scan, recover_bytes)


class IntentFramingTests(unittest.TestCase):
    def setUp(self):
        self.ledger = bytes.fromhex("ab" * 32)
        self.other_ledger = bytes.fromhex("cd" * 32)
        self.b = Binding("01"*32, "02"*32, "03"*32, 65850)
        self.i, self.p = Record(Kind.INTENT, self.b), Record(Kind.PREPARED, self.b)
        self.data, self.anchor = encode_history(self.ledger, (self.i, self.p))

    def verdict(self, data, anchor, observation=Observation.EXACT, owned=True):
        return recover_bytes(data, self.ledger, self.b, observation, trusted_anchor=anchor, owned=owned)

    def rehash(self, body):
        # Independent construction, not the frame encoder.
        return body + hashlib.sha256(b"ChunkShift.IntentLab.Frame.v1\0" + self.ledger + body).digest()

    def test_independent_layout_and_domain(self):
        # Exact byte layout, no reuse of implementation struct or hash helper.
        g = hashlib.sha256(b"ChunkShift.IntentLab.Genesis.v1\0" + self.ledger).digest()
        one = (b"CSILAB01" + b"\x01" + bytes(7) + (1).to_bytes(8, "big") + g +
               bytes.fromhex(self.b.transaction+self.b.pack+self.b.digest) +
               self.b.length.to_bytes(8, "big"))
        self.assertEqual(FRAME_BYTES, 192)
        self.assertEqual(self.data[:192], self.rehash(one))
        two = (b"CSILAB01" + b"\x02" + bytes(7) + (2).to_bytes(8, "big") +
               self.rehash(one)[-32:] + bytes.fromhex(self.b.transaction+self.b.pack+self.b.digest) +
               self.b.length.to_bytes(8, "big"))
        self.assertEqual(self.data, self.rehash(one)+self.rehash(two))
        self.assertEqual(self.anchor, Anchor(self.ledger, 2, self.rehash(two)[-32:]))

    def test_anchored_recovery_only(self):
        good = scan(self.data, self.ledger, trusted_anchor=self.anchor)
        self.assertEqual((good.state, good.records, good.verified_bytes, good.tip),
                         (ScanState.ANCHORED, (self.i, self.p), len(self.data), self.anchor.tip))
        self.assertIs(self.verdict(self.data, self.anchor), Verdict.PREPARED_REVIEW)
        for observation in (Observation.ABSENT, Observation.MISMATCH, Observation.UNREADABLE):
            self.assertIs(self.verdict(self.data, self.anchor, observation), Verdict.QUARANTINE)
        self.assertIs(self.verdict(self.data, self.anchor, owned=False), Verdict.QUARANTINE)
        self.assertIs(scan(self.data, self.ledger).state, ScanState.UNANCHORED)
        self.assertIs(self.verdict(self.data, None), Verdict.QUARANTINE)
        first, first_anchor = encode_history(self.ledger, (self.i,))
        self.assertIs(self.verdict(first, first_anchor), Verdict.INTENT_ONLY)
        empty, empty_anchor = encode_history(self.ledger, ())
        self.assertIs(self.verdict(empty, empty_anchor, Observation.ABSENT), Verdict.NO_INTENT)
        self.assertIs(self.verdict(empty, None, Observation.ABSENT), Verdict.QUARANTINE)

    def test_every_truncation_and_complete_record_rollback(self):
        for cut in range(len(self.data)):
            with self.subTest(cut=cut):
                candidate = self.data[:cut]
                s = scan(candidate, self.ledger, trusted_anchor=self.anchor)
                self.assertIs(s.state, ScanState.INCOMPLETE_TAIL if cut % 192 else ScanState.ANCHOR_MISMATCH)
                self.assertEqual(s.verified_bytes, cut // 192 * 192)
                self.assertEqual(s.records, (self.i,) if cut >= 192 else ())
                self.assertIs(self.verdict(candidate, self.anchor), Verdict.QUARANTINE)

    def test_every_single_bit_corruption(self):
        for index in range(len(self.data)):
            for bit in range(8):
                altered = bytearray(self.data)
                altered[index] ^= 1 << bit
                raw = bytes(altered)
                with self.subTest(index=index, bit=bit):
                    s = scan(raw, self.ledger, trusted_anchor=self.anchor)
                    self.assertIs(s.state, ScanState.CORRUPT)
                    self.assertEqual(s.verified_bytes, index // 192 * 192)
                    self.assertIs(self.verdict(raw, self.anchor), Verdict.QUARANTINE)

    def test_anchor_mismatch_even_for_valid_extension(self):
        first, old = encode_history(self.ledger, (self.i,))
        self.assertIs(scan(self.data, self.ledger, trusted_anchor=old).state, ScanState.ANCHOR_MISMATCH)
        self.assertIs(self.verdict(self.data, old), Verdict.QUARANTINE)
        self.assertIs(self.verdict(first, self.anchor), Verdict.QUARANTINE)
        other, other_anchor = encode_history(self.other_ledger, (self.i, self.p))
        self.assertIs(scan(other, self.ledger, trusted_anchor=self.anchor).state, ScanState.CORRUPT)
        self.assertIs(scan(self.data, self.ledger, trusted_anchor=other_anchor).state, ScanState.ANCHOR_MISMATCH)
        self.assertIs(scan(b"", self.ledger, trusted_anchor=Anchor(self.other_ledger, 0,
                          genesis(self.other_ledger))).state, ScanState.ANCHOR_MISMATCH)

    def test_structural_rejection_with_recomputed_digest(self):
        # magic, kind, reserved, sequence, prev link and physical length
        for pos, value in ((0, 0), (8, 3), (9, 1), (23, 2), (24, self.data[24]^1), (152, 255)):
            body = bytearray(self.data[:160])
            body[pos] = value
            with self.subTest(pos=pos):
                self.assertIs(scan(self.rehash(bytes(body)), self.ledger).state, ScanState.CORRUPT)
        zero_length = self.data[:152] + bytes(8)
        self.assertIs(scan(self.rehash(zero_length), self.ledger).state, ScanState.CORRUPT)

    def test_invalid_history_even_with_matching_anchor(self):
        other = Binding("04"*32, self.b.pack, "05"*32, 9)
        wrong = Binding(self.b.transaction, self.b.pack, "06"*32, 9)
        for records in ((self.p,), (self.i,self.i), (self.i,self.p,self.p),
                        (self.i,Record(Kind.INTENT,other)), (self.i,Record(Kind.PREPARED,wrong))):
            tip = genesis(self.ledger)
            frames = []
            for seq, record in enumerate(records, 1):
                frame = encode_frame(self.ledger, seq, tip, record)
                frames.append(frame)
                tip = frame[-32:]
            raw = b"".join(frames)
            anchor = Anchor(self.ledger, len(records), tip)
            with self.subTest(records=records):
                self.assertIs(scan(raw, self.ledger, trusted_anchor=anchor).state, ScanState.INVALID_HISTORY)
                self.assertIs(self.verdict(raw, anchor), Verdict.QUARANTINE)
                with self.assertRaises(InvalidIntent):
                    encode_history(self.ledger, records)

    def test_no_resynchronization_or_tail_repair(self):
        a,b = self.data[:192],self.data[192:]
        for raw in (b+a, b, a+a+b, a+b+b, bytes(192)+a+b):
            with self.subTest(length=len(raw)):
                self.assertIs(scan(raw, self.ledger, trusted_anchor=self.anchor).state, ScanState.CORRUPT)
                self.assertIs(self.verdict(raw, self.anchor), Verdict.QUARANTINE)
        for suffix in (b"\0", b"CSILAB01", b"\xff"*191):
            raw = self.data+suffix
            s = scan(raw, self.ledger, trusted_anchor=self.anchor)
            self.assertIs(s.state, ScanState.INCOMPLETE_TAIL)
            self.assertEqual(s.verified_bytes, len(self.data))
            self.assertIs(self.verdict(raw, self.anchor), Verdict.QUARANTINE)

    def test_bounded_history_and_invalid_inputs(self):
        records = tuple(Record(Kind.INTENT, Binding(f"{i:064x}", f"{i+1:064x}", "03"*32, MAX_LENGTH))
                        for i in range(MAX_RECORDS))
        data, anchor = encode_history(self.ledger, records)
        self.assertEqual(len(data), MAX_BYTES)
        self.assertIs(scan(data, self.ledger, trusted_anchor=anchor).state, ScanState.ANCHORED)
        self.assertIs(scan(data+b"\0", self.ledger, trusted_anchor=anchor).state, ScanState.LIMIT_EXCEEDED)
        with self.assertRaises(InvalidIntent):
            encode_history(self.ledger, records+(self.i,))
        for b in (Binding("01","02"*32,"03"*32,1), Binding("01"*32,"AB"*32,"03"*32,1),
                  Binding("01"*32,"02"*32,"03"*32,MAX_LENGTH+1)):
            with self.assertRaises(InvalidIntent):
                encode_history(self.ledger, (Record(Kind.INTENT,b),))
        with self.assertRaises(InvalidIntent):
            scan(bytearray(self.data), self.ledger)
        with self.assertRaises(InvalidIntent):
            scan(self.data, bytes(32))
        with self.assertRaises(InvalidIntent):
            Anchor(self.ledger, 0, bytes(32))
        self.assertIs(scan(self.data,self.ledger,trusted_anchor=True).state, ScanState.ANCHOR_MISMATCH)
