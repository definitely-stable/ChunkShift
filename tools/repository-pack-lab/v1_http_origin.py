"""Loopback HTTP/1.1 fixture. Only explicitly supplied immutable index files are served."""

from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import math
from pathlib import Path
import re
from select import select
from socket import SHUT_RDWR
from threading import Condition, Event, Thread

_NAME = re.compile(r"[0-9a-f]{64}\.(?:e2|gic|gix)")
_RANGE = re.compile(r"bytes=([0-9]{1,19})-([0-9]{1,19})")
_PHASE = re.compile(r"[0-9]{1,19}")
FAULTS = frozenset("""
    none drop-once drop-always drop-before-headers-once wrong-range wrong-total wrong-length
    ignore-range encoded changed-etag weak-etag precondition corrupt stall redirect forbidden
    missing-range duplicate-range multipart drop-then-change drop-then-corrupt
    drop-before-headers-always drop-each-once stall-peer missing-etag duplicate-etag precondition-open
    wrong-unit unknown-total missing-length duplicate-length oversized-headers transfer-coded
""".split())


class Origin(ThreadingHTTPServer):
    """Trace each GET in arrival order. A fault starts on an exact (basename, offset)."""

    daemon_threads = False  # server_close joins handlers after sockets have been shut down
    request_queue_size = 32

    def __init__(self, files, delay_ms=0, fault="none", target=None, *, target_phase=None, pace=None):
        self._files = {name: Path(path).resolve(strict=True) for name, path in files.items()}
        if not self._files or any(not _NAME.fullmatch(n) or not p.is_file() for n, p in self._files.items()):
            raise ValueError("Expected explicit index object basenames and files")
        if not math.isfinite(delay_ms) or not 0 <= delay_ms <= 60_000 or fault not in FAULTS:
            raise ValueError("Invalid origin settings")
        if target is not None and (not isinstance(target, tuple) or len(target) != 2 or
                                   target[0] not in self._files or type(target[1]) is not int or target[1] < 0):
            raise ValueError("Invalid fault target")
        if target_phase is not None and (type(target_phase) is not int or not 0 <= target_phase < 10**19):
            raise ValueError("Invalid fault phase")
        self._pace = pace  # Optional shared payload-byte scheduler across all accepted sockets.
        self._delay = delay_ms / 1000
        self._fault = fault
        self._target = target
        self._target_phase = target_phase
        self._retry_end = None
        self._interrupted = set()
        self._stalled = Event()
        self._clients = {}
        self._connections = 0
        self._events = []
        self._active = self._peak = 0
        self._changed = Condition()
        self._stopping = Event()
        super().__init__(("127.0.0.1", 0), _Handler)
        self.url = f"http://127.0.0.1:{self.server_port}/"

    def __enter__(self):
        self._thread = Thread(target=self.serve_forever, kwargs={"poll_interval": 0.01})
        self._thread.start()
        return self

    def __exit__(self, *args):
        self._stopping.set()
        self.shutdown()
        self._thread.join()
        with self._changed:
            for client in self._clients:
                with suppress(OSError):
                    client.shutdown(SHUT_RDWR)
        self.server_close()

    def get_request(self):
        client, address = super().get_request()
        with self._changed:
            # Count physical accepts even if the client never sends a GET.
            self._connections += 1
            self._clients[client] = self._connections
        return client, address

    def shutdown_request(self, request):
        with self._changed:
            self._clients.pop(request, None)
        super().shutdown_request(request)

    @property
    def connections(self):
        with self._changed:
            return self._connections

    @property
    def events(self):
        with self._changed:
            return [item.copy() for item in self._events]

    @property
    def active(self):
        with self._changed:
            return self._active

    @property
    def peak(self):
        with self._changed:
            return self._peak

    def wait_idle(self, timeout=2.0):
        with self._changed:
            return self._changed.wait_for(lambda: self._active == 0, timeout)

    def _next_fault(self, event):
        if self._target_phase is not None and event.get("phase") != self._target_phase:
            return "none"
        if self._target is None or self._target[0] != event["name"]:
            return "none"
        offset, end = event["offset"], event["offset"] + event["bytes"]
        if self._fault == "drop-each-once":
            if offset < self._target[1] or end in self._interrupted:
                return "none"
            self._interrupted.add(end)
            return "drop-once"
        if self._fault == "stall-peer" and offset >= self._target[1]:
            return "stall" if offset == self._target[1] else "wrong-range"
        if self._retry_end is not None:
            # Only retries of the same interval or a suffix can inherit a staged fault.
            return self._fault if self._target[1] <= offset and end == self._retry_end else "none"
        if self._target[1] != offset:
            return "none"
        fault = self._fault
        if fault.endswith("-once"):
            self._target = None
        elif fault in ("drop-always", "drop-then-change", "drop-then-corrupt"):
            self._retry_end = end
            if fault != "drop-always":
                self._fault = "changed-etag" if fault == "drop-then-change" else "corrupt"
                return "drop-once"
        return fault

    def _begin(self, event, client):
        with self._changed:
            if "phase" in event:
                event["connection"] = self._clients[client]
            self._active += 1
            self._peak = max(self._peak, self._active)
            if event["status"] in (200, 206):
                fault = event["fault"] = self._next_fault(event)
                event["status"] = {"forbidden": 403, "precondition": 412, "precondition-open": 412, "redirect": 302,
                                   "ignore-range": 200, "drop-before-headers-once": 0,
                                   "drop-before-headers-always": 0}.get(fault, event["status"])
            self._events.append(event)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True
    timeout = 10

    def log_message(self, *args):
        pass

    def handle(self):
        with suppress(ConnectionError):  # clients can reject a response before draining it
            super().handle()

    def do_GET(self):
        origin = self.server
        name = self.path.removeprefix("/")
        source = origin._files.get(name)
        ranges = self.headers.get_all("Range", [])
        matches = self.headers.get_all("If-Match", [])
        phases = self.headers.get_all("X-CS-Phase", [])
        tag = f'"{name[:64]}"'
        size = source.stat().st_size if source else 0
        offset, length = 0, size
        status = 200
        if not source or not self.path.startswith("/") or self.requestline.split()[1] != self.path:
            status = 404
        elif self.headers.get("Transfer-Encoding") or self.headers.get("Content-Length", "0") != "0":
            status = 400
        elif name.endswith(".e2"):
            span = _RANGE.fullmatch(ranges[0]) if len(ranges) == 1 else None
            if span and 0 <= (offset := int(span[1])) <= (end := int(span[2])) < size:
                length, status = end - offset + 1, 206
            else:
                status = 416
        elif ranges:
            status = 416
        if status in (200, 206) and matches and matches != [tag]:
            status = 412
        event = dict(name=name, offset=offset, bytes=length, range=bool(ranges),
                     ifMatch=self.headers.get("If-Match"), status=status, sent=0, fault="none")
        if phases:
            if len(phases) == 1 and _PHASE.fullmatch(phases[0]):
                event["phase"] = int(phases[0])
            else:
                event["status"] = 400
        origin._begin(event, self.connection)
        try:
            if origin._stopping.wait(origin._delay) or event["status"] == 0:
                self.close_connection = True
                return
            if origin._fault == "stall-peer" and event["fault"] == "wrong-range":
                origin._stalled.wait(timeout=1)
                origin._stopping.wait(0.03)
            self._reply(event, source, tag, size)
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        finally:
            with origin._changed:
                origin._active -= 1
                origin._changed.notify_all()

    def _reply(self, event, source, tag, size):
        status, fault = event["status"], event["fault"]
        self.send_response(status)
        if status not in (200, 206):
            if status == 302:
                self.send_header("Location", "/redirected")
            if status == 416:
                self.send_header("Content-Range", f"bytes */{size}")
            self.send_header("Content-Length", "0")
            if fault != "precondition-open":
                self.send_header("Connection", "close")
            self.end_headers()
            return

        start, length = event["offset"], event["bytes"]
        if status == 206 and fault != "missing-range":
            first = start + (fault == "wrong-range")
            total = "*" if fault == "unknown-total" else size + (fault == "wrong-total")
            unit = "items" if fault == "wrong-unit" else "bytes"
            value = f"{unit} {first}-{first + length - 1}/{total}"
            self.send_header("Content-Range", value)
            if fault == "duplicate-range":
                self.send_header("Content-Range", value)
        if fault == "changed-etag":
            tag = '"' + ("1" if tag[1] == "0" else "0") + tag[2:]
        if fault == "weak-etag":
            tag = "W/" + tag
        if fault == "encoded":
            self.send_header("Content-Encoding", "gzip")
        if fault == "multipart":
            self.send_header("Content-Type", "multipart/byteranges; boundary=example")
        if fault == "ignore-range":
            start, length = 0, size
        if fault == "wrong-length":
            length -= 1
        if fault == "oversized-headers":
            self.send_header("X-Long", "x" * 17000)
        if fault == "duplicate-etag":
            self.send_header("ETag", tag)
        if fault != "missing-etag":
            self.send_header("ETag", tag)
        if fault == "transfer-coded":
            self.send_header("Transfer-Encoding", "chunked")
        if fault == "duplicate-length":
            self.send_header("Content-Length", str(length))
        if fault in ("missing-length", "transfer-coded"):
            self.send_header("Connection", "close")
            self.close_connection = True
        else:
            self.send_header("Content-Length", str(length))
        self.end_headers()

        if fault in ("drop-once", "drop-always", "stall"):
            self.close_connection = True
            length = min(32, length - 1) if fault == "stall" else length // 2
        sent = 0
        with source.open("rb") as stream:
            stream.seek(start)
            while sent < length:
                block = stream.read(min(length - sent, 64 << 10))
                if not block:
                    raise ConnectionError("Fixture changed during transfer")
                if fault == "corrupt" and sent <= length // 2 < sent + len(block):
                    block = bytearray(block)
                    block[length // 2 - sent] ^= 1
                if self.server._pace is not None:
                    self.server._pace(event, len(block), self.server._stopping)
                if fault == "transfer-coded":
                    self.wfile.write(f"{len(block):x}\r\n".encode() + block + b"\r\n")
                else:
                    self.wfile.write(block)
                sent += len(block)
                with self.server._changed:
                    event["sent"] = sent
        if fault == "transfer-coded":
            self.wfile.write(b"0\r\n\r\n")
        if fault == "stall":
            self.server._stalled.set()
            while not self.server._stopping.is_set() and not select([self.connection], [], [], 0.02)[0]:
                pass
