"""Retained transfer audit and a corrupt create against the loopback sink."""

from contextlib import closing
from copy import deepcopy
from hashlib import sha256
from http.client import HTTPConnection
from http.server import HTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
import unittest

import v1_replication as replication
from v1_scale import REPO


class ReplicationTests(unittest.TestCase):
    def test_snapshot_and_incremental_transfers_are_distinct(self):
        path = REPO / "docs/research/results/data/REPO-INDEX-002-20261231-010/results.json"
        data = json.loads(path.read_bytes())
        replication.audit(data)
        for method, field in (("get", "gets"), ("put", "puts"), ("put", "bytes"), ("put", "duplicate"),
                              ("get", "ns"), ("put", "charges"), ("get", "charges")):
            invalid = deepcopy(data)
            row = next(r for r in invalid["samples"] if r["stage"] == "localized" and r["mode"] == "direct")
            self.assertEqual((row["put"]["puts"], row["get"]["gets"]), (3, 6))
            if field == "charges":
                row[method][field][2] = 0
            else:
                row[method][field] = 0
            with self.subTest(method=method, field=field), self.assertRaises(ValueError):
                replication.audit(invalid)

    def test_receiver_discards_unexpected_bytes_and_rejects_replacement(self):
        with TemporaryDirectory() as folder, HTTPServer(("127.0.0.1", 0), replication.Sink) as server:
            path = Path(folder) / "expected"
            server.allowed = {"/expected": (path, 3, sha256(b"abc").hexdigest())}
            server.stop, server.saved = Event(), []
            thread = Thread(target=server.serve_forever, args=(0.01,))
            thread.start()
            try:
                for name, body, status in (("/other", b"abc", 400), ("/expected", b"abc!", 400),
                                           ("/expected", b"abd", 400), ("/expected", b"abc", 201),
                                           ("/expected", b"def", 412)):
                    with closing(HTTPConnection(*server.server_address, timeout=5)) as http:
                        http.request("PUT", name, body, {"If-None-Match": "*"})
                        with http.getresponse() as response:
                            self.assertEqual(response.status, status)
                    if status == 400:
                        self.assertFalse(path.exists())
                self.assertEqual(path.read_bytes(), b"abc")
                self.assertEqual(server.saved, ["expected"])
            finally:
                server.stop.set()
                server.shutdown()
                thread.join()
