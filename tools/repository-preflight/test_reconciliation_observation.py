import itertools
import unittest

from anchor_framing import Identity, Record, encode
from anchor_storage_model import Read, ReadKind
from intent_framing import Anchor, MAX_BYTES, encode_frame, encode_history
from intent_model import Binding, InvalidIntent, Kind, Record as LedgerRecord
from reconciliation_observation import Observation, classify


class ReconciliationObservationTests(unittest.TestCase):
    def setUp(self):
        self.identity = Identity(b"\xcd"*32, b"\xab"*32)
        binding = Binding("01"*32, "02"*32, "03"*32, 65850)
        self.intent = LedgerRecord(Kind.INTENT, binding)
        self.prepared = LedgerRecord(Kind.PREPARED, binding)
        self.histories = [encode_history(self.identity.ledger, h)
                          for h in ((), (self.intent,), (self.intent, self.prepared))]
        self.current = [Read(ReadKind.BYTES, encode(Record(self.identity, a)))
                        for _, a in self.histories]
        self.ledger = [Read(ReadKind.BYTES, data) for data, _ in self.histories]
        self.missing = Read(ReadKind.MISSING)
        self.unavailable = Read(ReadKind.UNAVAILABLE)

    def observe(self, a, l, t=None, *, stable=True):
        return classify(self.identity, a, l, self.missing if t is None else t,
                        stable_exclusive=stable)

    def test_complete_count_matrix(self):
        for a, l in itertools.product(range(3), repeat=2):
            expected = (Observation.LEDGER_BEHIND if l < a else
                        Observation.UNANCHORED_EXTENSION if l > a else
                        Observation.EXACT_OBSERVED_ONLY)
            with self.subTest(anchor=a, ledger=l):
                self.assertIs(self.observe(self.current[a], self.ledger[l]), expected)

    def test_missing_unavailable_unstable_and_residual(self):
        for a, l, t in itertools.product(
                (self.missing, self.unavailable, self.current[1]),
                (self.missing, self.unavailable, self.ledger[1]),
                (self.missing, self.unavailable, self.current[2])):
            expected = (Observation.UNAVAILABLE if self.unavailable in (a, l, t) else
                        Observation.MISSING_ANCHOR if a is self.missing else
                        Observation.MISSING_LEDGER if l is self.missing else
                        Observation.RESIDUAL_TEMP if t is not self.missing else
                        Observation.EXACT_OBSERVED_ONLY)
            self.assertIs(self.observe(a, l, t), expected)
            self.assertIs(self.observe(a, l, t, stable=False), Observation.UNSTABLE)
        self.assertIs(self.observe(self.current[1], self.ledger[1],
                                  Read(ReadKind.BYTES, b"")), Observation.RESIDUAL_TEMP)

    def test_real_fault_shape_model_inputs(self):
        # pre-install or temp EIO: residual temp, old current, extended ledger.
        self.assertIs(self.observe(self.current[0], self.ledger[1], self.current[1]),
                      Observation.RESIDUAL_TEMP)
        # after rename, parent EIO or lost ACK: exact is still observation only.
        self.assertIs(self.observe(self.current[1], self.ledger[1]),
                      Observation.EXACT_OBSERVED_ONLY)
        # ledger ACK lost before anchor: no authority from valid extension.
        self.assertIs(self.observe(self.current[0], self.ledger[1]),
                      Observation.UNANCHORED_EXTENSION)

    def test_every_partial_frame_cut(self):
        data = self.histories[2][0]
        for offset in range(1, len(data)):
            if offset % 192:
                with self.subTest(offset=offset):
                    self.assertIs(self.observe(self.current[0], Read(ReadKind.BYTES, data[:offset])),
                                  Observation.INCOMPLETE_LEDGER)

    def test_corruption_and_bounds(self):
        data = self.histories[2][0]
        for offset in range(len(data)):
            bad = bytearray(data)
            bad[offset] ^= 1
            self.assertIs(self.observe(self.current[0], Read(ReadKind.BYTES, bytes(bad))),
                          Observation.INVALID_LEDGER)
        for offset in range(160):
            bad = bytearray(self.current[1].data)
            bad[offset] ^= 1
            self.assertIs(self.observe(Read(ReadKind.BYTES, bytes(bad)), self.ledger[1]),
                          Observation.INVALID_ANCHOR)
        self.assertIs(self.observe(self.current[0], Read(ReadKind.BYTES, bytes(MAX_BYTES+1))),
                      Observation.LIMIT_EXCEEDED)

    def test_checksum_valid_conflict_and_invalid_history(self):
        a = Anchor(self.identity.ledger, 1, b"\xff"*32)
        raw = Read(ReadKind.BYTES, encode(Record(self.identity, a)))
        for ledger in self.ledger[1:]:
            self.assertIs(self.observe(raw, ledger), Observation.TIP_CONFLICT)
        first, tip = self.histories[1]
        duplicate = encode_frame(self.identity.ledger, 2, tip.tip, self.intent)
        self.assertIs(self.observe(self.current[1], Read(ReadKind.BYTES, first+duplicate)),
                      Observation.INVALID_LEDGER)
        foreign = Identity(b"\xee"*32, self.identity.ledger)
        self.assertIs(self.observe(Read(ReadKind.BYTES, encode(Record(foreign, tip))),
                                  self.ledger[1]), Observation.INVALID_ANCHOR)

    def test_joint_rollback_and_invalid_inputs(self):
        # No external freshness signal: neither old nor new exact pair implies ACK.
        for n in range(3):
            self.assertIs(self.observe(self.current[n], self.ledger[n]),
                          Observation.EXACT_OBSERVED_ONLY)
        for args in ((None, self.current[0], self.ledger[0], self.missing, True),
                     (self.identity, b"", self.ledger[0], self.missing, True),
                     (self.identity, self.current[0], self.ledger[0], self.missing, 1)):
            with self.assertRaises(InvalidIntent):
                classify(*args[:4], stable_exclusive=args[4])
