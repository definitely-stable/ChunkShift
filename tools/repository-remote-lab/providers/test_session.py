"""Offline checks for the lab client and its pass/fail controls."""
from contextlib import contextmanager
import errno
import json
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from . import ProviderError, local_session
from .compare import BODY, Trial, exact
from .session import Response, _Session
from .services import startup, weed_command


def config():
    return dict(accessKeyId=secrets.token_hex(10), secretAccessKey=secrets.token_hex(20),
                prefix="/cdn-cgi/local/r2/s3", region="auto", port=12345)


class StartupTests(TestCase):
    def test_child_input_is_immutable_reopenable_and_anonymous(self):
        with TemporaryDirectory() as work:
            folder, local = Path(work), config()
            params, args = weed_command(folder, folder, local)
            self.assertIn("-s3.config=/dev/stdin", args)
            self.assertNotIn(local["secretAccessKey"], " ".join(args))
            self.assertFalse(list(folder.iterdir()))
            for settings in (params, local):
                with startup(settings) as fd:
                    self.assertEqual(os.fstat(fd).st_nlink, 0)
                    self.assertEqual(os.lseek(fd, 0, os.SEEK_CUR), 0)
                    source = Path("/proc/self/fd") / str(fd)
                    for _ in range(2):
                        self.assertEqual(json.loads(source.read_bytes()), settings)
                    with self.assertRaises(PermissionError):
                        os.write(fd, b"x")
                    with self.assertRaises(PermissionError):
                        os.ftruncate(fd, 0)
                with self.assertRaises(OSError) as exc:
                    os.fstat(fd)
                self.assertEqual(exc.exception.errno, errno.EBADF)

    def test_descriptor_closes_on_interruption(self):
        with self.assertRaises(EOFError):
            with startup(config()) as fd:
                raise EOFError
        with self.assertRaises(OSError) as exc:
            os.fstat(fd)
        self.assertEqual(exc.exception.errno, errno.EBADF)


class SessionTests(TestCase):
    def setUp(self):
        self.session = _Session(config(), 1, 16)

    def test_signed_url_scope_and_conditions(self):
        client = self.session
        for url, signed in [
            (client.presign_get("pack.bin"), "host"),
            (client.presign_put("pack.bin"), "host;if-none-match"),
            (client.presign_put("pack.bin", if_match='"current"'), "host;if-match"),
        ]:
            uri = urlsplit(url)
            self.assertEqual((uri.hostname, uri.port), ("127.0.0.1", 12345))
            self.assertEqual(uri.path, "/cdn-cgi/local/r2/s3/chunkshift-local-probe/pack.bin")
            query = parse_qs(uri.query)
            self.assertEqual(query["X-Amz-SignedHeaders"], [signed])
            self.assertEqual(query["X-Amz-Expires"], ["300"])

    def test_invalid_key_tag_and_lifetime(self):
        client = self.session
        for key in ("", "..", "a/..", "./b", "a//b", "//host/a", "a?b", "a#frag",
                    "a\\b", "x%2fy", "a" * 1025):
            with self.assertRaises(ValueError):
                client.presign_get(key)
        for tag in ("", "*", 'W/"weak"', "plain", '"a", "b"', '"a\nb"'):
            with self.assertRaises(ValueError):
                client.presign_put("ref-main.head", if_match=tag)
        for seconds in (True, 0, 301):
            with self.assertRaises(ValueError):
                client.presign_get("pack", expires=seconds)

    def test_closed_session_drops_signing_capability_on_error(self):
        @contextmanager
        def fake(*_):
            yield config(), 1

        with patch("providers.session.serve", fake):
            with self.assertRaises(EOFError):
                with local_session("miniflare", tools=Path(".")) as probe:
                    raise EOFError
            with self.assertRaises(RuntimeError):
                probe.presign_get("ref-main.head")

    def test_upload_rejects_oversize_and_symlink_without_network(self):
        with TemporaryDirectory() as work:
            big = Path(work) / "pack"
            big.write_bytes(b"a" * 17)
            link = Path(work) / "indirect"
            link.symlink_to(big)
            with self.assertRaises(ValueError):
                self.session.upload({"pack": big})
            with self.assertRaises(OSError):
                self.session.upload({"pack": link})
            with self.assertRaises(ValueError):
                self.session.put("pack", big.read_bytes())

    def test_upload_stages_one_explicit_object_at_a_time(self):
        seen = []

        def accept(method, key, data, headers):
            seen.append((method, key, data, headers))
            return Response(200, {"ETag": '"stored"'}, b"")

        with TemporaryDirectory() as work, patch.object(self.session, "_request", accept):
            path = Path(work) / "a"
            path.write_bytes(b"fixture")
            self.assertEqual(self.session.upload({"packs/pack-0": path}), {"packs/pack-0": '"stored"'})
            self.assertEqual(seen, [("PUT", "packs/pack-0", b"fixture", {"If-None-Match": "*"})])

    def test_get_rejects_truncation_ambiguous_framing_and_stale_tag(self):
        for fields in ({"Content-Length": "2"}, {"Content-Range": "bad"},
                       {"Transfer-Encoding": "chunked"}, {"ETag": '"old"'}):
            reply = Response(200, {"ETag": '"current"', "Content-Length": "1", **fields}, b"x")
            with patch.object(self.session, "_request", return_value=reply):
                with self.assertRaises(ValueError):
                    self.session.get("ref-main.head", if_match='"current"')

    def test_conflict_report_excludes_error_body(self):
        reply = Response(412, {}, b"<Code>PreconditionFailed</Code><Message>Private</Message>")
        with patch.object(self.session, "_request", return_value=reply):
            with self.assertRaises(ProviderError) as caught:
                self.session.put("ref-main.head", b"x", if_match='"old"')
        error = caught.exception
        self.assertEqual((error.status, error.code), (412, "PreconditionFailed"))
        self.assertNotIn("Private", str(error))

    def test_range_control_rejects_wrong_extent_body_or_status(self):
        tag = '"tag"'
        headers = {"Content-Length": "2", "ETag": tag, "Content-Range": f"bytes 2-3/{len(BODY)}"}
        self.assertTrue(exact(Response(206, headers, b"ok"), b"ok", tag, 2))
        for reply in (Response(200, headers, b"ok"), Response(206, headers, b"no"),
                      Response(206, {**headers, "Content-Range": "bytes 2-3/7"}, b"ok")):
            self.assertFalse(exact(reply, b"ok", tag, 2))

    def test_multiple_claimed_winners_fail_even_when_final_bytes_match_one(self):
        class DoubleWinner:
            @staticmethod
            def _request(method, key, data, headers, *, mode, barrier):
                if barrier is not None:
                    barrier.wait(timeout=2)
                    return Response(200, {"ETag": '"winner"'}, b"")
                if method == "PUT":
                    return Response(412, {}, b"")
                body = b"winner-new-0-0"
                return Response(200, {"Content-Length": str(len(body)), "ETag": '"winner"'}, body)

        trial = Trial(DoubleWinner())
        self.assertEqual(trial.race("new", 0), 0)
        self.assertFalse(trial.checks["new-0"])
