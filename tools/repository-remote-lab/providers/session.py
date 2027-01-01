"""Single-bucket test API. Only disposable local backends are accepted."""
from collections.abc import Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from http.client import HTTPConnection
import os
from pathlib import Path
import re
import stat
from urllib.parse import urlsplit

from botocore.auth import S3SigV4Auth, S3SigV4QueryAuth
from botocore.awsrequest import AWSRequest
from botocore.credentials import Credentials

from .services import BUCKET, HOST, serve


def _key(value: str) -> str:
    if (not isinstance(value, str) or not 1 <= len(value) <= 1024
            or not re.fullmatch(r"[a-zA-Z0-9._/-]+", value)
            or any(part in {"", ".", ".."} for part in value.split("/"))):
        raise ValueError("Expected a relative repository key with plain ASCII components")
    return value


def _tag(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r'"[!#-~]+"', value):
        raise ValueError("Expected a single quoted strong ETag")
    return value


def _condition(tag: str | None) -> dict[str, str]:
    return {"If-None-Match": "*"} if tag is None else {"If-Match": _tag(tag)}


class ProviderError(RuntimeError):
    def __init__(self, status, code):
        super().__init__(f"Local S3 request failed with HTTP {status} ({code})")
        self.status, self.code = status, code


@dataclass(frozen=True, repr=False)
class Response:
    status: int
    headers: dict
    body: bytes

    @property
    def error(self):
        if self.status >= 400:
            code = re.search(rb"<Code>([A-Za-z0-9._-]{1,60})</Code>", self.body)
            return code[1].decode("ascii") if code else "unknown"
        return None

    def require_success(self):
        if self.status != 200:
            raise ProviderError(self.status, self.error)


class _Session:
    def __init__(self, config, listeners, limit):
        self._credentials = Credentials(config["accessKeyId"], config["secretAccessKey"])
        self._port = config["port"]
        self._region = config["region"]
        self._limit = limit
        self.listeners = listeners
        self.origin = f"http://{HOST}:{self._port}{config['prefix']}/{BUCKET}/"

    def _active(self):
        if self._credentials is None:
            raise RuntimeError("The local session is closed")
        return self._credentials

    def _sign(self, method, key, headers, expires):
        if type(expires) is not int or not 1 <= expires <= 300:
            raise ValueError("Use a local lifetime between one and 300 seconds")
        req = AWSRequest(method=method, url=self.origin + _key(key), headers=headers)
        S3SigV4QueryAuth(self._active(), "s3", self._region, expires=expires).add_auth(req)
        return req.url

    def presign_get(self, key: str, *, expires: int = 300) -> str:
        """Return a short-lived URL for full or Range GET. Keep it out of logs."""
        return self._sign("GET", key, {}, expires)

    def presign_put(self, key: str, *, if_match: str | None = None, expires: int = 300) -> str:
        """Send If-None-Match: * by default, or If-Match with the exact supplied tag."""
        return self._sign("PUT", key, _condition(if_match), expires)

    def put(self, key: str, body: bytes, *, if_match: str | None = None) -> str:
        """Create only, or replace conditionally when given a quoted strong ETag."""
        response = self._request("PUT", _key(key), body, _condition(if_match))
        response.require_success()
        return _tag(response.headers.get("ETag"))

    def get(self, key: str, *, if_match: str | None = None) -> tuple[bytes, str]:
        conditions = {} if if_match is None else {"If-Match": _tag(if_match)}
        response = self._request("GET", _key(key), headers=conditions)
        response.require_success()
        tag = _tag(response.headers.get("ETag"))
        if ((if_match is not None and tag != if_match)
                or response.headers.get("Content-Length") != str(len(response.body))
                or {"Content-Range", "Content-Encoding", "Transfer-Encoding"} & response.headers.keys()):
            raise ValueError("Ambiguous full object response")
        return response.body, tag

    def upload(self, files: Mapping[str, Path]) -> dict[str, str]:
        """Upload only explicitly selected regular files in caller order, one at a time."""
        result = {}
        for key, path in files.items():
            _key(key)
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as source:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_size > self._limit:
                    raise ValueError("Use small regular fixture files")
                data = source.read(info.st_size + 1)
                if len(data) != info.st_size:
                    raise ValueError("Fixture length changed during upload")
            result[key] = self.put(key, data)
            del data
        return result

    def _request(self, method, key, data=None, headers=None, *, mode="signed", barrier=None):
        credentials = self._active()
        url = self.origin + _key(key) if key is not None else self.origin.rstrip("/")
        extra = {"Accept-Encoding": "identity", **(headers or {})}
        if method == "PUT":
            if not isinstance(data, bytes) or len(data) > self._limit:
                raise ValueError("Expected a bounded bytes fixture")
            extra.update({"Content-Length": str(len(data)), "Content-Type": "application/octet-stream"})
        if mode == "signed":
            req = AWSRequest(method=method, url=url, data=data, headers=extra)
            S3SigV4Auth(credentials, "s3", self._region).add_auth(req)
            extra = dict(req.headers)
        elif mode == "presigned":
            url = self.presign_get(key) if method == "GET" else self.presign_put(key, if_match=extra.get("If-Match"))
        elif mode != "anonymous":
            raise ValueError("Unknown request mode")
        uri = urlsplit(url)
        if uri.hostname != HOST or uri.port != self._port or uri.scheme != "http":
            raise ValueError("Unexpected destination")
        conn = HTTPConnection(HOST, self._port, timeout=12)
        try:
            conn.connect()
            if barrier:
                barrier.wait(timeout=10)
            target = uri.path + ("?" + uri.query if uri.query else "")
            conn.request(method, target, data, extra)
            resp = conn.getresponse()
            limit = self._limit if method == "GET" and resp.status in (200, 206) else 65536
            body = resp.read(limit + 1)
            if len(body) > limit or resp.read(1):
                raise ValueError("Response exceeds probe bound")
            fields = {}
            for name in ("ETag", "Content-Length", "Content-Range", "Content-Encoding",
                         "Transfer-Encoding", "x-amz-version-id"):
                values = resp.headers.get_all(name, [])
                if len(values) > 1:
                    raise ValueError(f"Ambiguous {name}")
                if values:
                    fields[name] = values[0]
            return Response(resp.status, fields, body)
        finally:
            conn.close()


@contextmanager
def local_session(provider: str, *, tools: Path, max_object_bytes: int = 64 << 20):
    """Own one isolated local provider until the with block exits."""
    if type(max_object_bytes) is not int or not 1 <= max_object_bytes <= 256 << 20:
        raise ValueError("Set a positive fixture object bound up to 256 MiB")
    with serve(provider, tools) as (config, listeners):
        instance = _Session(config, listeners, max_object_bytes)
        try:
            if provider == "seaweedfs":
                instance._request("PUT", None, b"").require_success()
            yield instance
        finally:
            instance._credentials = None
