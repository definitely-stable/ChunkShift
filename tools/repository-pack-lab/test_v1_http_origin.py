"""Small independent wire checks using the standard HTTP/1.1 client."""

from contextlib import closing
from http.client import HTTPConnection, IncompleteRead, RemoteDisconnected
from pathlib import Path
import unittest

from v1_http_origin import Origin


# One small payload. The URLs are synthetic object names and never filesystem paths.
SOURCE = Path(__file__)
PAYLOAD = SOURCE.read_bytes()
E2, GIX, GIC = (letter * 64 + ext for letter, ext in zip("abc", (".e2", ".gix", ".gic")))
FILES = {name: SOURCE for name in (E2, GIX, GIC)}
TAG = '"' + E2[:64] + '"'
TARGET = (E2, 8)


def connect(origin):
    return HTTPConnection("127.0.0.1", origin.server_port, timeout=2)


def request(client, name=E2, span="bytes=8-71", tag=TAG, phase=None):
    headers = {}
    if span is not None:
        headers["Range"] = span
    if tag is not None:
        headers["If-Match"] = tag
    if phase is not None:
        headers["X-CS-Phase"] = str(phase)
    client.request("GET", "/" + name, headers=headers)
    return client.getresponse()


class OriginTests(unittest.TestCase):
    def test_persistent_and_trace(self):
        files = FILES.copy()
        with Origin(files, delay_ms=1) as origin, closing(connect(origin)) as client:
            files.clear()
            self.assertEqual(origin.url, f"http://127.0.0.1:{origin.server_port}/")
            with request(client) as response:
                connection = client.sock
                self.assertIsNotNone(connection)
                self.assertEqual(response.status, 206)
                self.assertEqual(response.getheader("ETag"), TAG)
                self.assertEqual(response.getheader("Content-Range"), f"bytes 8-71/{len(PAYLOAD)}")
                self.assertEqual(response.getheader("Content-Length"), "64")
                self.assertEqual(response.read(), PAYLOAD[8:72])
            for name in (GIC, GIX):
                with request(client, name, None, None) as response:
                    self.assertIs(client.sock, connection)
                    self.assertEqual(response.status, 200)
                    self.assertEqual(response.getheader("ETag"), '"' + name[:64] + '"')
                    self.assertEqual(response.read(), PAYLOAD)
            self.assertTrue(origin.wait_idle())
            self.assertEqual(origin.peak, 1)
            events = origin.events
            self.assertEqual(events[0], dict(name=E2, offset=8, bytes=64, range=True, ifMatch=TAG,
                                             status=206, sent=64, fault="none"))
            self.assertEqual([e["name"] for e in events], [E2, GIC, GIX])
            events[0]["sent"] = 0
            self.assertEqual(origin.events[0]["sent"], 64)

    def test_connections_across_phases(self):
        with Origin(FILES) as origin:
            with closing(connect(origin)) as a, closing(connect(origin)) as b:
                # The first TCP accept need not be the first observed GET.
                a.connect()
                for client, phase in ((b, 0), (a, 0), (a, 1), (b, 1)):
                    with request(client, GIC, None, None, phase) as response:
                        self.assertEqual(response.read(), PAYLOAD)
                self.assertEqual(origin.connections, 2)
            with closing(connect(origin)) as c, request(c, phase=2) as response:
                self.assertEqual(response.read(), PAYLOAD[8:72])
            self.assertEqual(origin.connections, 3)
            self.assertEqual([(e["phase"], e["connection"]) for e in origin.events],
                             [(0, 2), (0, 1), (1, 1), (1, 2), (2, 3)])

    def test_phase_fault_on_reused_connection(self):
        for fault in ("drop-before-headers-once", "drop-once", "drop-always"):
            with self.subTest(fault=fault), Origin(FILES, fault=fault, target=TARGET, target_phase=1) as origin:
                with closing(connect(origin)) as client:
                    with request(client, phase=0) as warm:
                        self.assertEqual(warm.read(), PAYLOAD[8:72])
                    if fault == "drop-before-headers-once":
                        with self.assertRaises(RemoteDisconnected):
                            request(client, phase=1)
                        start = 8
                    else:
                        with request(client, phase=1) as response, self.assertRaises(IncompleteRead) as first:
                            response.read()
                        self.assertEqual(first.exception.partial, PAYLOAD[8:40])
                        start = 40
                with closing(connect(origin)) as retry, request(retry, span=f"bytes={start}-71", phase=1) as response:
                    if fault == "drop-always":
                        with self.assertRaises(IncompleteRead) as second:
                            response.read()
                        self.assertEqual(second.exception.partial, PAYLOAD[40:56])
                    else:
                        self.assertEqual(response.read(), PAYLOAD[start:72])
                with closing(connect(origin)) as later, request(later, span="bytes=40-71", phase=2) as response:
                    self.assertEqual(response.read(), PAYLOAD[40:72])
                self.assertTrue(origin.wait_idle())
                self.assertEqual([e["connection"] for e in origin.events], [1, 1, 2, 3])
                self.assertEqual([e["fault"] for e in origin.events],
                                 ["none", fault, "drop-always" if fault == "drop-always" else "none", "none"])
                self.assertEqual(origin.connections, 3)

    def test_phase_validation_and_absent_header(self):
        for phase in (-1, True, "1", 10**19):
            with self.assertRaises(ValueError):
                Origin(FILES, target_phase=phase)
        with Origin(FILES, fault="precondition", target=TARGET, target_phase=0) as origin:
            with closing(connect(origin)) as client, request(client) as response:
                self.assertEqual(response.read(), PAYLOAD[8:72])
            self.assertNotIn("phase", origin.events[0])
            self.assertNotIn("connection", origin.events[0])
            with closing(connect(origin)) as client, request(client, phase=0) as response:
                self.assertEqual(response.status, 412)
                self.assertEqual(response.read(), b"")
            for value in ("", "-1", "1.5", "1, 1", "9" * 20):
                with closing(connect(origin)) as client, request(client, phase=value) as response:
                    self.assertEqual(response.status, 400)
                    self.assertEqual(response.read(), b"")
            with closing(connect(origin)) as client:
                client.putrequest("GET", "/" + E2)
                client.putheader("Range", "bytes=8-71")
                client.putheader("X-CS-Phase", "1")
                client.putheader("X-CS-Phase", "1")
                client.endheaders()
                with client.getresponse() as response:
                    self.assertEqual(response.status, 400)
                    self.assertEqual(response.read(), b"")

    def test_reject_unsafe_and_invalid(self):
        with self.assertRaises(ValueError):
            Origin({"../" + E2: SOURCE})
        with Origin(FILES) as origin:
            invalid = [(E2, span, None, 416) for span in
                       (None, "bytes=0-", "bytes=-1", "bytes=1-0", "bytes=0-1,4-6", f"bytes=0-{len(PAYLOAD)}")]
            invalid.extend([(GIX, "bytes=0-3", None, 416), (E2, "bytes=0-3", "W/" + TAG, 412),
                            (GIC, None, TAG, 412)])
            invalid.extend((path, None, None, 404) for path in
                           ("/" + GIX, GIX + "?q=1", "../" + GIC, "%2e%2e/" + GIC, SOURCE.name))
            for name, span, tag, status in invalid:
                with self.subTest(name=name, span=span), closing(connect(origin)) as client:
                    with request(client, name, span, tag) as response:
                        self.assertEqual(response.status, status)
                        self.assertEqual(response.read(), b"")

    def test_headers_and_payload(self):
        tests = {
            "wrong-range": (206, "Content-Range", f"bytes 9-72/{len(PAYLOAD)}"),
            "wrong-total": (206, "Content-Range", f"bytes 8-71/{len(PAYLOAD)+1}"),
            "wrong-length": (206, "Content-Length", "63"),
            "ignore-range": (200, "Content-Length", str(len(PAYLOAD))),
            "changed-etag": (206, "ETag", '"0' + TAG[2:]),
            "weak-etag": (206, "ETag", "W/" + TAG),
            "missing-range": (206, "Content-Range", None),
            "duplicate-range": (206, "Content-Range", ", ".join([f"bytes 8-71/{len(PAYLOAD)}"] * 2)),
            "encoded": (206, "Content-Encoding", "gzip"),
            "multipart": (206, "Content-Type", "multipart/byteranges; boundary=example"),
            "precondition": (412, "Content-Length", "0"),
            "forbidden": (403, "Content-Length", "0"),
            "redirect": (302, "Location", "/redirected"),
            "corrupt": (206, "ETag", TAG),
        }
        for fault, (status, header, value) in tests.items():
            with self.subTest(fault=fault), Origin(FILES, fault=fault, target=TARGET) as origin:
                with closing(connect(origin)) as client, request(client) as response:
                    self.assertEqual(response.status, status)
                    self.assertEqual(response.getheader(header), value)
                    data = bytearray(response.read())
                    if fault == "corrupt":
                        data[32] ^= 1
                    expected = PAYLOAD if status == 200 else PAYLOAD[8:71 if fault == "wrong-length" else 72]
                    self.assertEqual(data, expected if status in (200, 206) else b"")

    def test_drop_before_headers(self):
        with Origin(FILES, fault="drop-before-headers-once", target=TARGET) as origin:
            with closing(connect(origin)) as client, self.assertRaises(RemoteDisconnected):
                request(client)
            with closing(connect(origin)) as client, request(client) as response:
                self.assertEqual(response.read(), PAYLOAD[8:72])
            self.assertEqual([e["status"] for e in origin.events], [0, 206])

    def test_retry_suffix(self):
        for fault in ("drop-once", "drop-always", "drop-then-change", "drop-then-corrupt"):
            with self.subTest(fault=fault), Origin(FILES, fault=fault, target=TARGET) as origin:
                with closing(connect(origin)) as client, request(client) as response:
                    with self.assertRaises(IncompleteRead) as first:
                        response.read()
                    self.assertEqual(first.exception.partial, PAYLOAD[8:40])
                with closing(connect(origin)) as client:
                    with request(client, span="bytes=40-70") as other:
                        self.assertEqual(other.read(), PAYLOAD[40:71])
                        self.assertEqual(other.getheader("ETag"), TAG)
                    with request(client, span="bytes=40-71") as suffix:
                        if fault == "drop-always":
                            with self.assertRaises(IncompleteRead) as second:
                                suffix.read()
                            self.assertEqual(second.exception.partial, PAYLOAD[40:56])
                        else:
                            self.assertEqual(suffix.getheader("ETag") == TAG, fault != "drop-then-change")
                            data = bytearray(suffix.read())
                            if fault == "drop-then-corrupt":
                                data[16] ^= 1
                            self.assertEqual(data, PAYLOAD[40:72])
                    if fault == "drop-once":
                        with request(client) as repeated:
                            self.assertEqual(repeated.read(), PAYLOAD[8:72])
                self.assertTrue(origin.wait_idle())
                self.assertEqual([e["sent"] for e in origin.events[:3]], [32, 31, 16 if fault == "drop-always" else 32])

    def test_parallel_stalls_and_cancellation(self):
        with Origin(FILES, fault="stall", target=TARGET) as origin:
            with closing(connect(origin)) as first, closing(connect(origin)) as second:
                with request(first) as a, request(second) as b:
                    self.assertEqual(a.read(32), PAYLOAD[8:40])
                    self.assertEqual(b.read(32), PAYLOAD[8:40])
                    self.assertEqual((origin.active, origin.peak), (2, 2))
                    self.assertFalse(origin.wait_idle(timeout=0.01))
            self.assertTrue(origin.wait_idle(timeout=1))
            self.assertEqual([e["sent"] for e in origin.events], [32, 32])

    def test_server_closes_unfinished_request(self):
        origin = Origin(FILES, fault="stall", target=TARGET)
        with closing(connect(origin)) as client:
            with origin:
                response = request(client)
                self.assertEqual(response.read(32), PAYLOAD[8:40])
            with response, self.assertRaises(IncompleteRead):
                response.read()
            self.assertEqual(origin.active, 0)


if __name__ == "__main__":
    unittest.main()
