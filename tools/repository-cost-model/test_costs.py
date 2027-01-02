from hashlib import sha256
import unittest

from costs import calculate, pinned, quote, tcp


class CostModel(unittest.TestCase):
    def test_integer_units(self):
        self.assertEqual(quote(1 << 40, 1_000_000, 1_000_000, 10**9)["usd_per_tib"],
                         {"charged": "5.490000", "included": "4.860000"})
        self.assertEqual(quote(1 << 39, 0, 0, 10**9)["usd_per_tib"]["charged"], "0.180000")

    def test_reject_invalid_counter(self):
        for values in ((0, 1, 0, 1), (10, -1, 0, 1), (10, 0, False, 2), (10, 0, 0, -1)):
            with self.subTest(values=values), self.assertRaises(ValueError):
                quote(*values)

    def test_reject_unpinned_or_ambiguous_evidence(self):
        with self.assertRaisesRegex(ValueError, "source pin"):
            pinned(b"old", sha256(b"new").hexdigest())
        row = dict(name="single", gets=1, bytes=100, entity=128)
        with self.assertRaisesRegex(ValueError, "order-dependent"):
            tcp([row, dict(row, gets=2)])
        with self.assertRaisesRegex(ValueError, "missing"):
            tcp([row])

    def test_replay(self):
        result = calculate()
        self.assertEqual(len(result["tcp"]), 12)
        self.assertEqual(len(result["providers"]), 9)
        self.assertEqual(result["tcp"]["tcp/throttle/cold"]["gets"], 9)
        self.assertEqual(result["tcp"]["tcp/local"]["body"], 0)
        commit = result["providers"]["G2 commit"]
        self.assertEqual((commit["gets"], commit["puts"], commit["body"]), (11, 10, 984036))
