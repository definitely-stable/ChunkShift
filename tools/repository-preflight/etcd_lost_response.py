"""Bounded one-connection TCP relay; no TLS termination, no request retry.

TLS 1.2 only in the experimental connection so record types remain visible.
The relay knows neither application plaintext nor TLS keys. The observer
must independently prove the expected committed state, not trust ciphertext.
"""
import hashlib
import http.client
import select
import socket
import ssl
import threading
import time

MAX_BYTES = 256 * 1024
MAX_RECORD = 18432
READ_ERRORS = (http.client.RemoteDisconnected, ssl.SSLEOFError, ConnectionResetError)


def require(ok, message):
    if not ok:
        raise ValueError(message)


class Records:
    def __init__(self):
        self.buffer = bytearray()
        self.total = 0

    def feed(self, data):
        self.total += len(data)
        require(self.total <= MAX_BYTES, "TLS transcript extent")
        self.buffer.extend(data)
        result = []
        while len(self.buffer) >= 5:
            kind, major, minor = self.buffer[:3]
            length = int.from_bytes(self.buffer[3:5], "big")
            require(kind in (20, 21, 22, 23) and major == 3 and
                    minor in (1, 2, 3) and length <= MAX_RECORD,
                    "invalid TLS 1.2 record")
            if len(self.buffer) < 5 + length:
                break
            raw = bytes(self.buffer[:5 + length])
            del self.buffer[:5 + length]
            result.append(raw)
        return result


class Relay:
    """One owned loopback connection, bounded worker, atomic downstream gate."""
    def __init__(self, upstream):
        require(type(upstream) is int and 0 < upstream < 65536, "invalid upstream")
        self.upstream = upstream
        self.listener = socket.socket()
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(1)
        self.listener.settimeout(5)
        self.port = self.listener.getsockname()[1]
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.dropped = threading.Event()
        self.connected = False
        self.armed = False
        self.closed = False
        self.error = None
        self.records = {"c2s": Records(), "s2c": Records()}
        self.events = []
        self.app_sent = False
        self.thread = threading.Thread(target=self._run, name="etcd-response-relay")

    def _event(self, kind, **fields):
        self.events.append(dict(sequence=len(self.events), time_ns=time.monotonic_ns(),
                                kind=kind, **fields))

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.close()

    def _run(self):
        try:
            with self.listener:
                downstream, address = self.listener.accept()
                with downstream, socket.create_connection(("127.0.0.1", self.upstream), 5) as upstream:
                    downstream.settimeout(2)
                    upstream.settimeout(2)
                    with self.lock:
                        self.connected = True
                        self._event("connected", client_port=address[1], upstream_port=self.upstream)
                    deadline = time.monotonic() + 20
                    while not self.stop.is_set():
                        require(time.monotonic() < deadline, "relay deadline")
                        ready, _, _ = select.select((downstream, upstream), (), (), .05)
                        for source in ready:
                            if self.stop.is_set():
                                break
                            direction = "c2s" if source is downstream else "s2c"
                            target = upstream if source is downstream else downstream
                            data = source.recv(16384)
                            require(bool(data), "unexpected transport EOF before cut")
                            with self.lock:
                                action = "drop" if self.armed and direction == "s2c" else "forward"
                                # Arm and forwarding are serialized; even a partial
                                # downstream record cannot cross the arm boundary.
                                if action == "forward":
                                    target.sendall(data)
                                self._event("bytes", direction=direction, action=action, count=len(data),
                                            ciphertext=data.hex())
                                for raw in self.records[direction].feed(data):
                                    self._event("record", direction=direction, action=action,
                                                record_type=raw[0], ciphertext=raw.hex())
                                    if self.armed and raw[0] == 23:
                                        if direction == "c2s":
                                            self.app_sent = True
                                        else:
                                            require(self.app_sent, "unsolicited server application record")
                                            self.dropped.set()
        except (OSError, ValueError) as exc:
            with self.lock:
                self.error = type(exc).__name__ + ": " + str(exc)
                self._event("error", error=self.error)
            self.dropped.set()

    def arm(self, client_port):
        with self.lock:
            require(self.connected and self.error is None and not self.armed and
                    not any(r.buffer for r in self.records.values()) and
                    self.events[0]["client_port"] == client_port, "invalid arm boundary")
            handshake = [e for e in self.events if e["kind"] == "record"]
            require(all(e["record_type"] != 23 for e in handshake) and
                    {e["direction"] for e in handshake if e["record_type"] == 22} == {"c2s", "s2c"},
                    "application bytes before arm or incomplete handshake")
            self.armed = True
            self._event("armed", client_port=client_port)

    def wait_for_drop(self):
        require(self.dropped.wait(5), "no server application record observed")
        with self.lock:
            require(self.error is None and self.app_sent, "relay failed before response")
            require(any(e["kind"] == "record" and e["action"] == "drop" and
                        e["record_type"] == 23 for e in self.events), "no dropped application record")

    def close(self):
        if self.closed:
            return
        self.stop.set()
        self.thread.join(7)
        require(not self.thread.is_alive(), "relay worker did not join")
        with self.lock:
            self.closed = True
            self._event("cut")

    def proof(self):
        require(self.closed and self.error is None and self.armed, "incomplete relay proof")
        verify_transcript(self.events)
        return dict(upstream_port=self.upstream, relay_port=self.port, events=self.events)


def verify_transcript(events):
    """Independent-of-HTTP evidence shape and fail-closed ordering checks."""
    require(type(events) is list and 7 <= len(events) <= 4096 and
            all(type(e) is dict and e.get("sequence") == i and
                type(e.get("time_ns")) is int for i, e in enumerate(events)), "invalid relay sequence")
    require(all(a["time_ns"] <= b["time_ns"] for a, b in zip(events, events[1:])), "nonmonotonic relay")
    require(events[0]["kind"] == "connected" and events[-1]["kind"] == "cut" and
            sum(e["kind"] == "armed" for e in events) == 1 and
            sum(e["kind"] == "connected" for e in events) == 1 and
            sum(e["kind"] == "cut" for e in events) == 1, "invalid relay lifecycle")
    armed = False
    app_sent = False
    handshake_directions = set()
    drop = False
    streams = {"c2s": Records(), "s2c": Records()}
    pending = []
    byte_counts = {}
    record_counts = {}
    for e in events:
        kind = e["kind"]
        if kind != "record":
            require(not pending, "unaccounted complete TLS record")
        if kind == "armed":
            require(not any(r.buffer for r in streams.values()) and
                    handshake_directions == {"c2s", "s2c"} and
                    e["client_port"] == events[0]["client_port"], "invalid arm proof")
            armed = True
        elif kind in ("bytes", "record"):
            direction = e["direction"]
            require(direction in ("c2s", "s2c"), "unknown direction")
            action = "drop" if armed and direction == "s2c" else "forward"
            require(e["action"] == action, "post-arm downstream forwarding")
            key = (armed, direction, action)
            if kind == "bytes":
                require(type(e["count"]) is int and 0 < e["count"] <= 16384, "invalid byte count")
                raw = bytes.fromhex(e["ciphertext"])
                require(len(raw) == e["count"], "chunk extent differs")
                pending.extend((direction, action, frame) for frame in streams[direction].feed(raw))
                byte_counts[key] = byte_counts.get(key, 0) + e["count"]
            else:
                raw = bytes.fromhex(e["ciphertext"])
                require(bool(pending) and pending.pop(0) == (direction, action, raw) and
                        raw[0] == e["record_type"], "record differs from actual chunk stream")
                record_counts[key] = record_counts.get(key, 0) + len(raw)
                require(armed or raw[0] != 23, "pre-arm application record")
                if not armed and raw[0] == 22:
                    handshake_directions.add(direction)
                if armed and raw[0] == 23:
                    if direction == "c2s":
                        app_sent = True
                    else:
                        require(app_sent, "response before request")
                        drop = True
        else:
            require(kind in ("connected", "cut"), "unexpected relay event")
    require(app_sent and drop and not pending, "missing application request/response records")
    # Full records must account for all forwarded bytes. A trailing partial
    # downstream record may have been discarded at cut; it was never forwarded.
    for key in set(byte_counts) | set(record_counts):
        total, parsed = byte_counts.get(key, 0), record_counts.get(key, 0)
        require(0 < total <= MAX_BYTES and parsed <= total and
                (key[2] == "drop" or parsed == total), "byte/record accounting differs")


def send_once(relay, context, path, body, expected_peer_sha256, observer):
    """Send one request after real end-to-end TLS handshake; cut before HTTP read.

    The observer executes through a separate direct connection after a full
    server application record was dropped and before downstream cut.
    """
    require(context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname and
            context.minimum_version == context.maximum_version == ssl.TLSVersion.TLSv1_2 and
            context.keylog_filename is None,
            "strict experimental TLS profile required")
    require(type(body) is bytes and 0 < len(body) <= 8192 and path == "/v3/kv/txn", "invalid request")
    conn = http.client.HTTPSConnection("127.0.0.1", relay.port, context=context, timeout=10)
    try:
        conn.connect()
        sock = conn.sock
        peer = hashlib.sha256(sock.getpeercert(binary_form=True)).hexdigest()
        require(sock.version() == "TLSv1.2" and peer == expected_peer_sha256, "foreign TLS endpoint")
        conn.auto_open = 0  # forbid implicit reconnect
        relay.arm(sock.getsockname()[1])
        conn.request("POST", path, body=body, headers={"Content-Type": "application/json"})
        require(conn.sock is sock, "unexpected connection change")
        relay.wait_for_drop()
        observed_at = time.monotonic_ns()
        observer()
        observer_done = time.monotonic_ns()
        relay.close()
        try:
            reply = conn.getresponse()
        except READ_ERRORS as exc:
            result = dict(status=None, response=None, error=type(exc).__name__,
                          tls_version="TLSv1.2", peer_sha256=peer,
                          observer_started_ns=observed_at, observer_done_ns=observer_done,
                          client_error_ns=time.monotonic_ns(), relay=relay.proof())
            drop_ns = next(e["time_ns"] for e in result["relay"]["events"]
                           if e["kind"] == "record" and e["action"] == "drop" and e["record_type"] == 23)
            cut_ns = result["relay"]["events"][-1]["time_ns"]
            require(drop_ns <= observed_at <= observer_done <= cut_ns <= result["client_error_ns"],
                    "observer/cut chronology differs")
            return result
        raise ValueError("unexpected HTTP response delivered: " + str(reply.status))
    finally:
        conn.close()
