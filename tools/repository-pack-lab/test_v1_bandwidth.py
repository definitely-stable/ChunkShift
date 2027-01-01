"""Known mixed queries, counterbalanced orders and independent shared-link checks."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
from http.client import HTTPConnection
from itertools import pairwise, permutations
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from threading import Barrier, Event
from time import monotonic_ns
import unittest
from unittest.mock import patch

import v1_bandwidth as study
from v1_http_origin import Origin


class QueryTests(unittest.TestCase):
    def test_equal_hit_and_body_counts(self):
        queries = {}
        for name, witness, gets in (
                ("clustered", "61b5433ce6c1618b07494f4f63fcd35e2b2f52d64c389458e8d75882360d8acc", (16, 5, 16, 6)),
                ("gapped", "b0dfd5ae74e46a40dc7711f9263e7143ca36ec08e5024028140bab0a4e880adc", (16, 13, 16, 13))):
            blob, actual, digest = study.oracle.workload(1, name)
            keys = study.first.query_keys(blob)
            self.assertEqual(keys, sorted(set(keys)))
            self.assertEqual((1000, 750, witness), (len(keys), actual, digest))
            queries[name] = set(keys)
            for (k, cap), count in zip(study.HTTP, gets, strict=True):
                spans, waves = study.review.plan(study.Case(0, name, k, cap).trial)
                self.assertEqual(count, len(spans))
                self.assertEqual(16 * 1_048_530, sum(s["bytes"] for s in spans))
                self.assertEqual(k, max(w["count"] for w in waves))
                self.assertLessEqual(max(w["bytes"] for w in waves), 16 << 20)
        # Check that every miss is really absent across the full corpus.
        selected = set.union(*queries.values())
        for i in range(10**6):
            selected.discard(sha256(struct.pack("<Q", i)).digest())
        for items in queries.values():
            self.assertEqual(250, len(items & selected))

    def test_counterbalanced_orders(self):
        plans = list(study.planned())
        self.assertEqual(75, len(plans))
        for scenario in study.QUERIES:
            for arms in (study.HTTP, study.LOCAL):
                rows = [[(c.k, c.cap) for c in plans if c.scenario == scenario and
                         c.round == i and (c.k, c.cap) in arms] for i in range(len(arms))]
                for row in [*rows, *zip(*rows, strict=True)]:
                    self.assertCountEqual(row, arms)
                if arms == study.HTTP:
                    self.assertEqual(Counter(permutations(arms, 2)), Counter(p for row in rows for p in pairwise(row)))
                    precedence = [row.index((2, 8)) < row.index((4, 4)) for row in rows]
                    self.assertTrue(all(x != y for x, y in pairwise(precedence)))

    def test_screen_needs_both_size_and_wins(self):
        self.assertTrue(study.screen([8, 8, 10, 8], [10] * 4, .9))
        self.assertFalse(study.screen([9.5] * 4, [10] * 4, .9))
        self.assertFalse(study.screen([1, 1, 11, 11], [10] * 4, .9))


class BandwidthTests(unittest.TestCase):
    def test_per_lane_limits_are_insufficient(self):
        # A 64 KiB block needs 625,000 ns at 100 MiB/s. The last 1-byte tail
        # on lane 1 needs 10 ns and cannot skip the reservation on lane 2.
        events = [dict(connection=1, sent=65537), dict(connection=2, sent=65536)]
        good = [1, 0, 625000, 2, 0, 1250000, 1, 625000, 625010]
        study.replay(good, events, 2)
        for offset, value in ((0, 2), (0, 3), (0, True), (1, 1), (2, 624999), (4, -1), (5, 625000),
                              (6, 2), (7, 624999), (8, 625009)):
            changed = good.copy()
            changed[offset] = value
            with self.subTest(offset=offset, value=value), self.assertRaises(ValueError):
                study.replay(changed, events, 2)
        for changes in (good[:-3], good + good[-3:], good[:-1]):
            with self.assertRaises(ValueError):
                study.replay(changes, events, 2)
        with self.assertRaises(ValueError):
            study.replay(good, events, 1.25)

    def test_cancel_pending_wait(self):
        stopped = Event()
        stopped.set()
        with patch.object(study, "monotonic_ns", return_value=0), self.assertRaises(ConnectionAbortedError):
            study.SharedLink()(dict(connection=1, phase=0), study.BLOCK, stopped)

    def test_two_real_sockets_share_one_link(self):
        name = "1" * 64 + ".gix"
        payload = b"x" * (5 * 65536 + 111)
        link = study.SharedLink()
        gate = Barrier(2, timeout=3)

        def fetch():
            with closing(HTTPConnection("127.0.0.1", origin.server_port, timeout=3)) as client:
                client.connect()
                gate.wait()
                client.request("GET", "/" + name, headers={"X-CS-Phase": "1"})
                with client.getresponse() as response:
                    self.assertEqual(200, response.status)
                    self.assertEqual(payload, response.read())

        with TemporaryDirectory() as root:
            path = Path(root) / name
            path.write_bytes(payload)
            with Origin({name: path}, pace=link) as origin, ThreadPoolExecutor(2) as pool:
                start = monotonic_ns()
                for f in [pool.submit(fetch), pool.submit(fetch)]:
                    f.result()
                elapsed = monotonic_ns() - start
                self.assertTrue(origin.wait_idle())
                self.assertEqual(2, origin.connections)
                self.assertEqual(12 * 3, len(link.charges[1]))
                self.assertGreaterEqual(elapsed * study.RATE, 2 * len(payload) * study.NS)
                study.replay(link.charges[1], origin.events, elapsed / 10**6)


if __name__ == "__main__":
    unittest.main()
