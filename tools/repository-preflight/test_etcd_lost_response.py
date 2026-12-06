import copy
import socket
import threading
import unittest
from etcd_lost_response import Records, Relay, verify_transcript


def record(kind, data=b"abc"):
    return bytes((kind, 3, 3)) + len(data).to_bytes(2, "big") + data


class LostResponseTests(unittest.TestCase):
    def test_fragmented_records(self):
        r = Records()
        a, b = record(22), record(23, b"xyz")
        self.assertEqual(r.feed(a[:3]), [])
        self.assertEqual(r.feed(a[3:] + b[:6]), [a])
        self.assertEqual(r.feed(b[6:]), [b])
        for raw in (b"\x00\x03\x03\x00\x00", b"\x17\x03\x03\xff\xff"):
            with self.assertRaises(ValueError):
                Records().feed(raw)

    def test_actual_tcp_gate(self):
        handshake, request, response = record(22), record(23, b"request"), record(23, b"response")
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            listener.settimeout(4)
            errors = []
            def exact(sock, n):
                data = b""
                while len(data) < n:
                    chunk = sock.recv(n - len(data))
                    if not chunk:
                        raise ValueError("unexpected EOF")
                    data += chunk
                return data
            def upstream():
                try:
                    with listener.accept()[0] as s:
                        s.settimeout(4)
                        self.assertEqual(exact(s, len(handshake)), handshake)
                        s.sendall(handshake)
                        self.assertEqual(exact(s, len(request)), request)
                        s.sendall(response[:4]); s.sendall(response[4:])
                        self.assertEqual(s.recv(1), b"")
                except Exception as exc:
                    errors.append(exc)
            thread = threading.Thread(target=upstream)
            thread.start()
            try:
                with Relay(listener.getsockname()[1]) as relay:
                    with socket.create_connection(("127.0.0.1", relay.port), 4) as client:
                        client.sendall(handshake)
                        self.assertEqual(exact(client, len(handshake)), handshake)
                        relay.arm(client.getsockname()[1])
                        client.sendall(request)
                        relay.wait_for_drop()
                        relay.close()
                        self.assertEqual(client.recv(1), b"")
                        proof = relay.proof()["events"]
                        verify_transcript(proof)
                        for mutate in (
                            lambda e: e.update(action="forward"),
                            lambda e: e.update(ciphertext="170303ffff"),
                            lambda e: e.update(sequence=-1),
                        ):
                            changed = copy.deepcopy(proof)
                            target = next(e for e in changed if e["kind"] == "record" and e["action"] == "drop")
                            mutate(target)
                            with self.assertRaises(ValueError):
                                verify_transcript(changed)
            finally:
                thread.join(5)
            self.assertFalse(thread.is_alive())
            self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
