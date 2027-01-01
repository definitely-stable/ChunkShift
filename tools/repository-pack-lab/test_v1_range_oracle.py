"""Check byte budgets, exact geometry and answer witnesses independently of the range reader."""

from hashlib import sha256
from itertools import product
import struct
import unittest

import v1_first as first
import v1_range_oracle as oracle

SIZE = 1_048_530
SMALL = 1_018_770
BASE = 7_328


class RangeOracleTests(unittest.TestCase):
    def test_matched_inputs_and_cache_subset(self):
        queries = {}
        for name, slots, hits, witness in (
            ("adjacent", range(8), 6, "564648b983aee0abbba78b144f1f1f18e8b4e057d3fd230bb645ae3fab7daa9b"),
            ("scattered", range(0, 16, 2), 6, "863502db4cb3a30300edbbbecd34ebb23d0bdba40bdff124a45ed93b831a3baf"),
            ("alternating", range(0, 8, 2), 3, "0628a433b25fa839ebc692427754a3d25675341df051750eaa2b04b2a60637cc"),
        ):
            blob, actual, digest = oracle.workload(1, name)
            self.assertEqual((hits, witness), (actual, digest))
            self.assertEqual(tuple(slots), oracle.touched(1, name))
            keys = first.query_keys(blob)
            self.assertEqual(keys, sorted(set(keys)))
            self.assertEqual(len(slots), len(keys))
            queries[name] = keys
        self.assertEqual(queries["alternating"], queries["adjacent"][::2])
        self.assertEqual(queries["alternating"], queries["scattered"][:4])

        # Verify the claimed hits and misses against all real SHA-256 keys
        # while retaining only the small requested subset.
        selected = set().union(*queries.values())
        real = set()
        for i in range(1_000_000):
            key = sha256(struct.pack("<Q", i)).digest()
            if key in selected:
                real.add(key)
        for name, keys in queries.items():
            self.assertEqual([3] if name == "alternating" else [3, 6],
                             [i for i, key in enumerate(keys) if key not in real])

    def test_contiguous_equal_bytes_and_holes(self):
        adjacent = oracle.ranges(1, oracle.touched(1, "adjacent"), 8 << 20, 8)
        scattered = oracle.ranges(1, oracle.touched(1, "scattered"), 8 << 20, 8)
        self.assertEqual([dict(first=0, count=8, offset=BASE, bytes=8 * SIZE)], adjacent)
        self.assertEqual([dict(first=i, count=1, offset=BASE + i * SIZE, bytes=SIZE)
                          for i in range(0, 16, 2)], scattered)
        self.assertEqual(adjacent[0]["bytes"], sum(row["bytes"] for row in scattered))
        self.assertEqual([], oracle.ranges(1, [], 1, 1))
        self.assertEqual([dict(first=1, count=2, offset=BASE + SIZE, bytes=2 * SIZE),
                          dict(first=4, count=1, offset=BASE + 4 * SIZE, bytes=SIZE)],
                         oracle.ranges(1, [1, 2, 4], 8 << 20, 8))

    def test_hard_bounds_and_exact_fit(self):
        for byte_cap, count_cap, counts in ((3 * SIZE, 8, [3, 3, 2]), (3 * SIZE - 1, 8, [2] * 4),
                                            (8 * SIZE, 3, [3, 3, 2]), (SIZE, 8, [1] * 8)):
            spans = oracle.ranges(1, range(8), byte_cap, count_cap)
            self.assertEqual(counts, [s["count"] for s in spans])
        # Slot 15 is shorter than its neighbors. Do not model fixed strides.
        pair = oracle.ranges(1, [15, 16], SMALL + SIZE, 2)
        self.assertEqual([dict(first=15, count=2, offset=BASE + 15 * SIZE, bytes=SMALL + SIZE)], pair)
        self.assertEqual(2, len(oracle.ranges(1, [15, 16], SMALL + SIZE - 1, 2)))
        self.assertEqual(SMALL, oracle.ranges(1, [15], SMALL, 1)[0]["bytes"])
        with self.assertRaises(ValueError):
            oracle.ranges(1, [15, 16], SIZE - 1, 1)

    def test_original_inputs_and_full_coverage(self):
        for goal, count, total in ((1, 64, 66_994_208), (2, 32, 64_497_184), (4, 16, 63_248_672),
                                   (8, 8, 62_624_416), (16, 4, 62_312_288)):
            for name, n in (("point", 1), ("eight", 8), ("dense", 1000)):
                self.assertEqual(first.workload("real", str(n)), oracle.workload(goal, name))
            self.assertEqual(1, len(oracle.touched(goal, "point")))
            self.assertEqual(tuple(range(count)), oracle.touched(goal, "dense"))
            spans = oracle.ranges(goal, range(count), 16 << 20, 8)
            offset = 160 + 112 * count
            for span in spans:
                self.assertEqual(offset, span["offset"])
                offset += span["bytes"]
            self.assertEqual(total, offset)

    def test_minimum_request_count_for_every_subset_around_short_slot(self):
        # Exhaustive suffix partitions independently check optimality on
        # six slots, including the short slot at index 15.
        sizes = {k: SIZE if k != 15 else SMALL for k in range(12, 18)}
        caps = (SIZE, SIZE + SMALL - 1, SIZE + SMALL, 2 * SIZE, 2 * SIZE + SMALL, 16 << 20)
        for mask, cap, limit in product(range(64), caps, range(1, 7)):
            slots = [k for k in sizes if mask >> (k - 12) & 1]
            spans = oracle.ranges(1, slots, cap, limit)
            covered = [i for s in spans for i in range(s["first"], s["first"] + s["count"])]
            self.assertEqual(slots, covered)
            best = [0] * (len(slots) + 1)
            for i in reversed(range(len(slots))):
                best[i] = 1 + min(best[j] for j in range(i + 1, min(len(slots), i + limit) + 1)
                                  if slots[j - 1] - slots[i] == j - i - 1
                                  and sum(sizes[k] for k in slots[i:j]) <= cap)
            self.assertEqual(best[0], len(spans))

    def test_invalid_requests(self):
        for slots in ([1, 1], [1, 0], [-1], [64], [True], [0.5]):
            with self.subTest(slots=slots), self.assertRaises(ValueError):
                oracle.ranges(1, slots, SIZE, 1)
        for b, n in ((0, 1), (SIZE, 0), (SIZE, False), (SIZE - 1, 8)):
            with self.assertRaises(ValueError):
                oracle.ranges(1, [1], b, n)
        for g, name in ((2, "adjacent"), (3, "point"), (1, "unknown")):
            with self.assertRaises(ValueError):
                oracle.workload(g, name)
