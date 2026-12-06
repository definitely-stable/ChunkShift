"""Tools-only authenticated JSON gateway; no production trust or credential export."""
import hashlib
import http.client
import json
import ssl

from checkpoint_provider import wire
from etcd_witness import LIMIT, decode, header, integer
from intent_model import InvalidIntent
from recovery_proposal import require

ROLES = ("root", "writer", "reader", "foreign")
PERMISSION = (403, 7, "etcdserver: permission denied")
NO_USER = (400, 3, "etcdserver: user name is empty")
BAD_TOKEN = (401, 16, "etcdserver: invalid auth token")
BAD_PASSWORD = (400, 3, "etcdserver: authentication failed, invalid user ID or password")
CN_REJECT = (400, None, "CommonName of client sending a request against gateway will be ignored and not used as expected\n")
PATHS = frozenset("/v3/" + p for p in (
    "kv/range", "kv/txn", "kv/put", "kv/deleterange",
    "auth/user/add", "auth/user/get", "auth/user/grant", "auth/user/list",
    "auth/role/add", "auth/role/get", "auth/role/grant", "auth/enable",
    "auth/disable", "auth/status", "auth/authenticate"))


def refusal(status, raw, expected):
    if expected == CN_REJECT:
        require(type(status) is int and status == 400 and raw == CN_REJECT[2].encode("ascii"),
                "not the exact gateway CN refusal")
        return
    reply = decode(raw)
    require(expected in (PERMISSION, NO_USER, BAD_TOKEN, BAD_PASSWORD) and
            type(status) is int and status == expected[0] and
            set(reply) <= {"code", "message", "details"} and
            type(reply.get("code")) is int and reply["code"] == expected[1] and
            reply.get("message") == expected[2] and reply.get("details", []) == [],
            "not the exact expected RBAC refusal")


def redacted_request(body):
    return {k: ("<redacted>" if k == "password" else v) for k, v in body.items()}


def clean(raw, secrets):
    """Do not publish passwords, tokens or PEM private keys even on failure."""
    require(type(raw) is bytes and b"PRIVATE KEY-----" not in raw and
            all(s.encode("ascii") not in raw for s in secrets if s), "secret in evidence")


class AuthChannel:
    """One HTTP request, one TLS connection, explicitly selected bearer token.

    Tokens are bound to an identity by the trusted lab supervisor, NOT by
    the TLS protocol. The gateway does not support certificate CN auth.
    """
    def __init__(self, port, context, peer, principal, token, token_id, events, secrets, *, accept=True):
        require(type(port) is int and 0 < port < 65536 and
                isinstance(context, ssl.SSLContext) and context.verify_mode == ssl.CERT_REQUIRED and
                context.check_hostname and context.minimum_version >= ssl.TLSVersion.TLSv1_2 and
                context.keylog_filename is None, "invalid RBAC TLS context")
        require(principal in ROLES and (token is None) == (token_id is None), "invalid role/token binding")
        self.port, self.context, self.peer = port, context, peer
        self.principal, self.token, self.token_id = principal, token, token_id
        require(type(accept) is bool and (accept or token is None), "Accept omission is negative-only")
        self.events, self.secrets, self.accept = events, secrets, accept

    def request(self, path, body):
        require(path in PATHS and type(body) is dict, "unexpected RBAC route")
        raw = wire(body)
        require(len(raw) <= 8192, "oversized RBAC request")
        row = dict(path=path, request=redacted_request(body), status=None, response=None,
                   principal=self.principal, token_id=self.token_id,
                   accept_header="application/json" if self.accept else None)
        clean(wire(row), self.secrets)
        conn = http.client.HTTPSConnection("127.0.0.1", self.port, context=self.context, timeout=10)
        try:
            conn.connect()
            sock = conn.sock
            actual_peer = hashlib.sha256(sock.getpeercert(binary_form=True)).hexdigest()
            require(actual_peer == self.peer and sock.version() in ("TLSv1.2", "TLSv1.3"),
                    "unexpected RBAC TLS endpoint")
            row.update(peer_sha256=actual_peer, tls_version=sock.version())
            conn.auto_open = 0
            headers = {"Content-Type": "application/json"}
            if self.accept:
                headers["Accept"] = "application/json"
            if self.token is not None:
                headers["Authorization"] = self.token
            conn.request("POST", path, body=raw, headers=headers)
            require(conn.sock is sock, "unexpected RBAC reconnect")
            response = conn.getresponse()
            row["status"] = response.status
            data = response.read(LIMIT + 1)
            require(len(data) <= LIMIT, "oversized RBAC reply")
            if path == "/v3/auth/authenticate" and response.status == 200:
                reply = decode(data)
                token = reply.get("token")
                require(type(token) is str and 16 <= len(token) <= 1024 and
                        token.isascii() and all(33 <= ord(c) <= 126 for c in token) and
                        token not in self.secrets and set(reply) == {"header", "token"},
                        "invalid or reused token")
                self.secrets.add(token)
                safe = dict(reply, token="<redacted>")
                row["response"] = wire(safe).decode("utf-8")
            else:
                clean(data, self.secrets)
                row["response"] = data.decode("utf-8")
            require(response.status == 200, "RBAC gateway rejected request")
            return decode(data)
        except (OSError, http.client.HTTPException, UnicodeError) as exc:
            row["error"] = type(exc).__name__
            raise InvalidIntent("RBAC transport unavailable") from exc
        finally:
            conn.close()
            self.events.append(row)


def validate_header(reply, cluster, member, term, revision=None):
    """Auth RPCs may omit the MVCC revision; KV replies must match exactly."""
    h = reply.get("header")
    require(type(h) is dict and
            integer(h.get("cluster_id"), maximum=(1 << 64)-1) == cluster and
            integer(h.get("member_id"), maximum=(1 << 64)-1) == member and
            integer(h.get("raft_term"), maximum=(1 << 64)-1) == term,
            "foreign RBAC response identity")
    if revision is not None:
        require(header(h, cluster)[1] == revision, "unexpected KV revision")


def validate_permissions(reply, expected):
    """Only explicit exact-key permissions, no prefix or hidden range grants."""
    require(set(reply) <= {"header", "perm"} and type(reply.get("perm")) is list,
            "invalid role permission inventory")
    actual = []
    for p in reply["perm"]:
        require(type(p) is dict and set(p) <= {"key", "permType", "perm_type", "range_end", "rangeEnd"}
                and not ({"permType", "perm_type"} <= set(p)) and
                not ({"range_end", "rangeEnd"} <= set(p)) and
                p.get("range_end", p.get("rangeEnd", "")) == "",
                "role has a range permission")
        kind = p.get("permType", p.get("perm_type", "READ"))
        require(kind in ("READ", "READWRITE") and type(p.get("key")) is str,
                "unexpected permission type")
        actual.append((p["key"], kind))
    require(len(actual) == len(expected) and set(actual) == set(expected), "role permissions differ")
