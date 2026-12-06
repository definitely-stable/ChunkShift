import hashlib
import ssl
import unittest
from unittest.mock import patch

from checkpoint_provider import wire
from etcd_rbac import (PERMISSION, NO_USER, BAD_TOKEN, BAD_PASSWORD, CN_REJECT,
                       refusal, clean, redacted_request, validate_permissions, AuthChannel)
from intent_model import InvalidIntent


class RbacTests(unittest.TestCase):
    def test_exact_refusal(self):
        for expected in (PERMISSION, NO_USER, BAD_TOKEN, BAD_PASSWORD):
            status, code, message = expected
            raw = wire(dict(code=code, message=message, details=[]))
            refusal(status, raw, expected)
            for s, body in ((200, raw), (503, raw), (status, wire(dict(code=True, message=message))),
                            (status, wire(dict(code=code, message=message, kvs=[]))),
                            (status, wire(dict(code=code, message="other"))),
                            (status, b'{"code":7,"code":7,"message":"etcdserver: permission denied"}')):
                with self.subTest(expected=expected, body=body), self.assertRaises(InvalidIntent):
                    refusal(s, body, expected)

    def test_gateway_cn_guard_not_rbac(self):
        raw = CN_REJECT[2].encode("ascii")
        refusal(400, raw, CN_REJECT)
        for status, body, expected in ((200, raw, CN_REJECT), (400, raw[:-1], CN_REJECT),
                                       (400, raw, NO_USER), (403, raw, PERMISSION)):
            with self.assertRaises(InvalidIntent):
                refusal(status, body, expected)

    def test_secret_redaction(self):
        secret = "high-entropy-disposable-password"
        self.assertEqual(redacted_request(dict(name="writer", password=secret)),
                         dict(name="writer", password="<redacted>"))
        clean(b'{"token":"<redacted>"}', {secret})
        for raw in (secret.encode(), b"-----BEGIN PRIVATE KEY-----"):
            with self.assertRaises(InvalidIntent):
                clean(raw, {secret})

    def test_accept_header_and_negative_only_omission(self):
        context = ssl.create_default_context()
        context.keylog_filename = None
        peer = hashlib.sha256(b"test-server").hexdigest()
        token = "disposable-mock-token"
        with self.assertRaises(InvalidIntent):
            AuthChannel(1234, context, peer, "writer", token, "0:writer", [], {token}, accept=False)
        for accept, credential in ((True, token), (True, None), (False, None)):
            events = []
            token_id = "0:writer" if credential else None
            channel = AuthChannel(1234, context, peer, "writer", credential, token_id,
                                  events, {token}, accept=accept)
            with patch("etcd_rbac.http.client.HTTPSConnection") as factory:
                conn = factory.return_value
                conn.sock.getpeercert.return_value = b"test-server"
                conn.sock.version.return_value = "TLSv1.3"
                conn.getresponse.return_value.status = 200
                conn.getresponse.return_value.read.return_value = b"{}"
                self.assertEqual(channel.request("/v3/kv/range", {}), {})
                headers = conn.request.call_args.kwargs["headers"]
                self.assertEqual(headers.get("Accept"), "application/json" if accept else None)
                self.assertEqual(headers.get("Authorization"), credential)
                self.assertEqual(events[0]["accept_header"], headers.get("Accept"))
                self.assertNotIn(token, wire(events).decode("ascii"))

    def test_exact_permissions(self):
        expected = [("a2V5", "READ"), ("b3RoZXI=", "READWRITE")]
        good = [dict(key="a2V5"), dict(key="b3RoZXI=", permType="READWRITE")]
        validate_permissions(dict(header={}, perm=good), expected)
        for bad in (good[:1], good + good[:1], [dict(good[0], range_end="AA=="), good[1]],
                    [dict(good[0], permType="READWRITE"), good[1]],
                    [dict(good[0], permType="READ", perm_type="READ"), good[1]]):
            with self.assertRaises(InvalidIntent):
                validate_permissions(dict(header={}, perm=bad), expected)


if __name__ == "__main__":
    unittest.main()
