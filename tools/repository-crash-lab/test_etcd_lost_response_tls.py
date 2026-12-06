"""Hosted Linux-only transport integration control, not an etcd qualification."""
import hashlib
import json
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "repository-preflight"))
from etcd_lost_response import Relay, send_once


class RealTlsTransportTest(unittest.TestCase):
    def test_end_to_end_mtls_and_dropped_response(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def openssl(*args):
                subprocess.run(["openssl", *args], cwd=root, check=True,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
            openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=transport-control-ca", "-keyout", "ca.key", "-out", "ca.crt",
                    "-addext", "basicConstraints=critical,CA:TRUE",
                    "-addext", "keyUsage=critical,keyCertSign,cRLSign")
            for leaf, usage in (("server", "serverAuth"), ("client", "clientAuth")):
                openssl("req", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=" + leaf,
                        "-keyout", leaf + ".key", "-out", leaf + ".csr")
                (root / "ext").write_text("subjectAltName=IP:127.0.0.1\nextendedKeyUsage=" + usage + "\n")
                openssl("x509", "-req", "-in", leaf + ".csr", "-CA", "ca.crt", "-CAkey", "ca.key",
                        "-CAcreateserial", "-days", "1", "-extfile", "ext", "-out", leaf + ".crt")
            server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            server.load_cert_chain(root / "server.crt", root / "server.key")
            server.load_verify_locations(root / "ca.crt")
            server.verify_mode = ssl.CERT_REQUIRED
            server.minimum_version = server.maximum_version = ssl.TLSVersion.TLSv1_2
            client = ssl.create_default_context(cafile=str(root / "ca.crt"))
            client.load_cert_chain(root / "client.crt", root / "client.key")
            client.minimum_version = client.maximum_version = ssl.TLSVersion.TLSv1_2
            cert = ssl.PEM_cert_to_DER_cert((root / "server.crt").read_text())
            fingerprint = hashlib.sha256(cert).hexdigest()
            body = json.dumps({"compare": [], "success": [], "failure": []}).encode()
            result = []; errors = []
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0)); listener.listen(1); listener.settimeout(5)
                def serve():
                    try:
                        raw, _ = listener.accept()
                        with raw, server.wrap_socket(raw, server_side=True) as conn:
                            conn.settimeout(10)
                            self.assertEqual(conn.version(), "TLSv1.2")
                            self.assertTrue(conn.getpeercert(binary_form=True))
                            with conn.makefile("rb") as f:
                                self.assertEqual(f.readline(), b"POST /v3/kv/txn HTTP/1.1\r\n")
                                headers = {}
                                while (line := f.readline()) != b"\r\n":
                                    key, value = line.split(b":", 1)
                                    headers[key.lower()] = value.strip()
                                result.append(f.read(int(headers[b"content-length"])))
                                conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n{}")
                                # Keep the upstream alive until the relay cut.
                                self.assertEqual(conn.recv(1), b"")
                    except Exception as exc:
                        errors.append(exc)
                thread = threading.Thread(target=serve); thread.start()
                try:
                    with Relay(listener.getsockname()[1]) as relay:
                        observation = send_once(relay, client, "/v3/kv/txn", body, fingerprint,
                                                lambda: self.assertEqual(result, [body]))
                        self.assertIsNone(observation["status"])
                        self.assertIsNone(observation["response"])
                        self.assertEqual(observation["peer_sha256"], fingerprint)
                        self.assertEqual(observation["tls_version"], "TLSv1.2")
                finally:
                    thread.join(12)
                self.assertFalse(thread.is_alive())
                self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
