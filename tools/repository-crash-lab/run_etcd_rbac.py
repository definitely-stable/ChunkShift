"""R1-C.3c.6c.8a — actual three-voter mTLS + exact-key gateway RBAC."""
import argparse
from dataclasses import asdict, replace
import hashlib
import json
import os
from pathlib import Path
import secrets
import signal
import ssl
import socket
import subprocess
import sys
import tempfile
import time

from run_etcd_failover import Cluster, credentials, RELEASE, NAMES
from run_etcd_witness import command, write, tls, record, denied
from checkpoint_provider import wire
from durable_trust import admit
from durable_trust_corpus import fixture, provision, witnesses, reference_seal
from etcd_witness import Client, Snapshot, bootstrap, b64, seal
from etcd_failover import parse_status, agreement
from etcd_rbac import (AuthChannel, ROLES, PERMISSION, NO_USER, BAD_TOKEN, BAD_PASSWORD, CN_REJECT,
                       refusal, clean, validate_header, validate_permissions)
from intent_model import InvalidIntent
from recovery_proposal import require
from recovery_proposal_corpus import seeds, requested

QUALIFICATION = "ETCD_RBAC_ONLY"
MAX_LOG = 4 * 1024 * 1024


def fingerprint(path):
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(path.read_text(encoding="ascii"))).hexdigest()


def role_credentials(root, evidence):
    # etcd rejects nonempty client CN on the authenticated JSON gateway.
    # Distinct OU-only leaves retain mTLS identity; native root is separate.
    for role in (*ROLES, "root-native"):
        subject = "/CN=root" if role == "root-native" else "/OU=rbac-" + role
        command("openssl", "req", "-newkey", "rsa:2048", "-nodes", "-subj", subject,
                "-keyout", role + ".key", "-out", role + ".csr", cwd=root)
        write(root / (role + ".ext"), b"extendedKeyUsage=clientAuth\n")
        command("openssl", "x509", "-req", "-in", role + ".csr", "-CA", "ca.crt",
                "-CAkey", "ca.key", "-CAcreateserial", "-out", role + ".crt",
                "-days", "2", "-sha256", "-extfile", role + ".ext", cwd=root)
        command("openssl", "verify", "-CAfile", "ca.crt", "-purpose", "sslclient", role + ".crt", cwd=root)
        write(evidence / (role + ".crt"), (root / (role + ".crt")).read_bytes())
    require(len({fingerprint(root / (r + ".crt")) for r in (*ROLES, "root-native")}) == len(ROLES) + 1, "role leaf collision")


def final_status(cluster, prior, revision):
    # Native maintenance diagnostics use the separately owned root CN leaf.
    # No credentials on argv other than paths, no bearer token or password.
    args = [str(cluster.ctl), "--endpoints=" + ",".join(cluster.endpoints),
            "--cacert=" + str(cluster.root / "ca.crt"), "--cert=" + str(cluster.root / "root-native.crt"),
            "--key=" + str(cluster.root / "root-native.key"), "--dial-timeout=2s",
            "--command-timeout=2s", "--write-out=json", "endpoint", "status"]
    deadline = time.monotonic() + 60
    for attempt in range(60):
        require(all(p.poll() is None for p in cluster.processes.values()), "member died during RBAC")
        if time.monotonic() >= deadline:
            break
        result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
        require(len(result.stdout) <= 65536 and len(result.stderr) <= 65536, "status extent")
        detail = dict(stage="final", nodes=[0, 1, 2], attempt=attempt, argv=args,
                      stdout=result.stdout.decode("utf-8"), stderr=result.stderr.decode("utf-8"),
                      exitcode=result.returncode, accepted=False)
        try:
            require(result.returncode == 0, "root status command failed")
            rows = parse_status(result.stdout, cluster.endpoints)
            agreement(rows, revision=revision, prior=prior)
            detail.update(accepted=True, members=[asdict(m) for m in rows])
        except InvalidIntent as exc:
            detail["error"] = str(exc)
        cluster.event("status", **detail)
        if detail["accepted"]:
            return rows
        time.sleep(.2)
    raise InvalidIntent("bounded final status timeout")


def no_client_certificate(cluster, node):
    # TLS1.2 only for deterministic handshake-alert negative. All actual
    # authenticated KV traffic uses the accepted TLS >=1.2 profile.
    ctx = tls(cluster.root, client=False)
    ctx.maximum_version = ssl.TLSVersion.TLSv1_2
    result = dict(node=node, tls_profile="TLSv1.2", presented_client_certificate=False)
    try:
        with socket.create_connection(("127.0.0.1", cluster.ports[node]), timeout=5) as raw:
            with ctx.wrap_socket(raw, server_hostname="127.0.0.1"):
                raise InvalidIntent("TLS without client certificate unexpectedly accepted")
    except ssl.SSLError as exc:
        result.update(error=type(exc).__name__, reason=exc.reason)
        require(exc.reason in ("SSLV3_ALERT_HANDSHAKE_FAILURE", "TLSV13_ALERT_CERTIFICATE_REQUIRED",
                               "TLSV1_ALERT_CERTIFICATE_REQUIRED"), "not explicit client-cert refusal")
    finally:
        cluster.event("tls-negative", **result)


def cas_request(old, new):
    key = b64(old.key.encode("ascii"))
    return dict(compare=[dict(key=key, target="MOD", result="EQUAL", mod_revision=str(old.revision)),
                         dict(key=key, target="VALUE", result="EQUAL", value=seal(old.witness))],
                success=[dict(request_put=dict(key=key, value=seal(new)))], failure=[])


def run(binary, ctl, root, evidence):
    credentials(root, evidence)
    role_credentials(root, evidence)
    for name, exe, arg, label in (("etcd", binary, "--version", b"etcd Version: "),
                                   ("etcdctl", ctl, "version", b"etcdctl version: ")):
        version = command(exe, arg)
        write(evidence / (name + "-version.txt"), version)
        require([line for line in version.splitlines() if line.startswith(label)] ==
                [label + RELEASE.encode("ascii")], "wrong pinned binary version")
    # Keep process logs private until scanned. Never publish raw credentials.
    logdir = root / "logs"
    logdir.mkdir()
    timeline, rows, inputs, cases = [], [], [], []
    cluster = Cluster(binary, ctl, root, logdir, timeline)
    passwords = {r: secrets.token_hex(32) for r in ROLES}
    require(len(set(passwords.values())) == len(ROLES), "password collision")
    wrong_password = secrets.token_hex(32)
    bad_token = "invalid-disposable-rbac-token"
    confidential = set(passwords.values()) | {wrong_password}
    tokens = {}
    cert_hash = {r: fingerprint(root / (r + ".crt")) for r in (*ROLES, "client")}
    peers = {i: fingerprint(root / (n + "-server.crt")) for i, n in enumerate(NAMES)}
    prefix = "/chunkshift-lab/" + cluster.token
    rev = 1

    def request(node, role, stage, path=None, body=None, *, call=None, expect=None,
                authenticated=True, invalid_token=False, revision=None, leaf=None, accept=True):
        require(cluster.processes[node].poll() is None, "RBAC member exited")
        events = []
        tok = bad_token if invalid_token else tokens[(node, role)] if authenticated else None
        ident = "invalid" if invalid_token else f"{node}:{role}" if authenticated else None
        leaf = role if leaf is None else leaf
        require(leaf == role or (leaf == "client" and expect == CN_REJECT and not authenticated),
                "unexpected TLS leaf selection")
        require(accept or (stage == "no-accept-no-token" and not authenticated and
                           not invalid_token and expect == PERMISSION), "unexpected Accept omission")
        ch = AuthChannel(cluster.ports[node], tls(root, leaf=leaf), peers[node],
                         role, tok, ident, events, confidential, accept=accept)
        try:
            if call is None:
                call = lambda cl, channel: channel.request(path, body)
            if expect is not None:
                require(denied(lambda: call(Client(ch, cluster.cluster), ch)), "unauthorized call returned")
                require(len(events) == 1 and events[0]["response"] is not None and
                        "error" not in events[0], "no actual RBAC gateway refusal")
                row = events[0]
                refusal(row["status"], row["response"].encode("utf-8"), expect)
                return None
            value = call(Client(ch, cluster.cluster), ch)
            require(len(events) == 1 and events[0]["status"] == 200 and
                    events[0]["response"] is not None, "missing actual RBAC success")
            raw = json.loads(events[0]["response"])
            validate_header(raw, cluster.cluster, cluster.members[node], cluster.term, revision)
            return value
        finally:
            cluster.event("gateway", node=node, stage=stage, role=role, client_leaf=leaf, client_sha256=cert_hash[leaf],
                          events=events)

    def read(node, role, stage, key, want, revision):
        actual = request(node, role, stage, call=lambda cl, ch: cl.read(key), revision=revision)
        require(actual == want, "linearizable RBAC read differs: " + stage)

    def reject(node, role, stage, path=None, body=None, *, call=None):
        request(node, role, stage, path, body, call=call, expect=PERMISSION)

    def policy(node, stage):
        status = request(node, "root", stage + "-status", "/v3/auth/status", {})
        require(status.get("enabled") is True and type(status.get("authRevision")) is str and
                status["authRevision"].isdigit() and int(status["authRevision"]) > 0,
                "auth not enabled")
        users = request(node, "root", stage + "-users", "/v3/auth/user/list", {})
        require(set(users) == {"header", "users"} and type(users["users"]) is list and
                len(users["users"]) == len(ROLES) and set(users["users"]) == set(ROLES),
                "unexpected RBAC user, including internal gateway CN")
        for role in ROLES:
            user = request(node, "root", stage + "-user", "/v3/auth/user/get", dict(name=role))
            require(set(user) == {"header", "roles"} and user["roles"] == [role], "unexpected user roles")
        for role in ROLES[1:]:
            reply = request(node, "root", stage + "-role", "/v3/auth/role/get", dict(role=role))
            validate_permissions(reply, grants[role])
        return int(status["authRevision"])

    try:
        cluster.start()
        initial, leader = cluster.status("initial", (0, 1, 2), 1)
        grants = {r: [] for r in ROLES[1:]}
        for i, case in enumerate(seeds()):
            cp, histories, images, sources = fixture(case)
            p = provision(cp, "independent")
            w = witnesses(p, histories)
            fork = reference_seal(p, 2, histories["fork"][0])
            require(fork != w["new"], "negative candidate equals successful one")
            main = prefix + f"/{i}/main"
            race = prefix + f"/{i}/race"
            inputs.append(dict(case=case.key, scope=requested(case).name,
                repository=cp.identity.repository.hex(), ledger=cp.identity.ledger.hex(),
                binding=asdict(cp.binding), suite=cp.suite,
                domains=[p.repository_domain, p.source_domain, p.witness_domain],
                histories={k: v[0].hex() for k, v in histories.items()},
                seals=dict(old=asdict(w["old"]), new=asdict(w["new"]), fork=asdict(fork))))
            cases.append(dict(case=case, p=p, w=w, fork=fork, sources=sources, main=main, race=race))
            grants["writer"].append((b64(main.encode()), "READWRITE"))
            grants["reader"].append((b64(main.encode()), "READ"))
            grants["foreign"].append((b64(race.encode()), "READWRITE"))
        require(len(cases) == 6, "seed count")
        for role in ROLES:
            request(leader, "root", "setup-role", "/v3/auth/role/add", dict(name=role), authenticated=False)
            request(leader, "root", "setup-user", "/v3/auth/user/add",
                    dict(name=role, password=passwords[role]), authenticated=False)
            request(leader, "root", "setup-grant", "/v3/auth/user/grant",
                    dict(user=role, role=role), authenticated=False)
        for role in ROLES[1:]:
            for key, kind in grants[role]:
                request(leader, "root", "setup-permission", "/v3/auth/role/grant",
                        dict(name=role, perm=dict(key=key, permType=kind)), authenticated=False)
        request(leader, "root", "enable-auth", "/v3/auth/enable", {}, authenticated=False)
        # Each token acquired once from its own endpoint after enabling auth.
        for node in range(3):
            for role in ROLES:
                reply = request(node, role, "authenticate", "/v3/auth/authenticate",
                                dict(name=role, password=passwords[role]), authenticated=False)
                tokens[node, role] = reply["token"]
            request(node, "writer", "wrong-password", "/v3/auth/authenticate",
                    dict(name="writer", password=wrong_password), authenticated=False, expect=BAD_PASSWORD)
            key = cases[0]["main"]
            body = dict(key=b64(key.encode()), serializable=False)
            request(node, "writer", "no-token", "/v3/kv/range", body, authenticated=False, expect=NO_USER)
            request(node, "writer", "no-accept-no-token", "/v3/kv/range", body,
                    authenticated=False, expect=PERMISSION, accept=False)
            request(node, "writer", "invalid-token", "/v3/kv/range", body,
                    authenticated=False, invalid_token=True, expect=BAD_TOKEN)
            request(node, "writer", "gateway-cn-refused", "/v3/kv/range", body,
                    authenticated=False, expect=CN_REJECT, leaf="client")
            no_client_certificate(cluster, node)
        before_policy = [policy(node, "before-policy") for node in range(3)]
        require(len(set(before_policy)) == 1, "auth revision disagreement")
        for item in cases:
            for field in ("main", "race"):
                key = item[field]
                read(leader, "root", "before-genesis", key, None, rev)
                rev += 1
                require(request(leader, "root", "genesis", call=lambda cl, ch:
                    bootstrap(ch, cluster.cluster, key, item["w"]["old"]), revision=rev) is True,
                    "genesis refused")
                snap = Snapshot(key, item["w"]["old"], rev, rev, 1)
                read(leader, "root", "genesis-readback", key, snap, rev)
                item["old_" + field] = snap
        require(rev == 13, "genesis revision")
        for node in range(3):
            for role in ROLES[1:]:
                reject(node, role, "admin-escalation", "/v3/auth/user/grant", dict(user=role, role="root"))
                reject(node, role, "admin-disable", "/v3/auth/disable", {})
        for i, item in enumerate(cases):
            node = i % 3
            main, race = item["old_main"], item["old_race"]
            new, fork = item["w"]["new"], item["fork"]
            mk, rk = b64(main.key.encode()), b64(race.key.encode())
            read(node, "reader", "reader-current", main.key, main, rev)
            read(node, "writer", "writer-current", main.key, main, rev)
            read(node, "foreign", "foreign-current", race.key, race, rev)
            reject(node, "reader", "reader-cas", call=lambda cl, ch: cl.cas(main, new))
            reject(node, "writer", "writer-foreign-read", call=lambda cl, ch: cl.read(race.key))
            reject(node, "writer", "writer-foreign-cas", call=lambda cl, ch: cl.cas(race, new))
            reject(node, "foreign", "foreign-main-read", call=lambda cl, ch: cl.read(main.key))
            reject(node, "foreign", "foreign-main-cas", call=lambda cl, ch: cl.cas(main, new))
            reject(node, "reader", "reader-foreign-read", call=lambda cl, ch: cl.read(race.key))
            # Deliberately malformed-for-policy requests sent directly, not
            # through the strict normal Client. No success accepted.
            mixed = cas_request(main, new)
            foreign_put = dict(request_put=dict(key=rk, value=seal(new)))
            reject(node, "writer", "foreign-compare", "/v3/kv/txn",
                   dict(mixed, compare=cas_request(race, new)["compare"]))
            reject(node, "writer", "foreign-success", "/v3/kv/txn",
                   dict(mixed, success=mixed["success"] + [foreign_put]))
            reject(node, "writer", "foreign-failure", "/v3/kv/txn",
                   dict(mixed, failure=[foreign_put]))
            reject(node, "writer", "writer-foreign-delete", "/v3/kv/deleterange", dict(key=rk))
            reject(node, "writer", "writer-foreign-put", "/v3/kv/put", dict(key=rk, value=seal(new)))
            reject(node, "reader", "reader-put", "/v3/kv/put", dict(key=mk, value=seal(new)))
            reject(node, "reader", "reader-delete", "/v3/kv/deleterange", dict(key=mk))
            spanning = dict(key=mk, range_end=b64(race.key.encode() + b"\0"), serializable=False)
            reject(node, "writer", "writer-spanning-range", "/v3/kv/range", spanning)
            reject(node, "reader", "reader-spanning-range", "/v3/kv/range", spanning)
            rev += 1
            require(request(node, "writer", "writer-cas", call=lambda cl, ch: cl.cas(main, new),
                            revision=rev) is True, "authorized CAS refused")
            current = Snapshot(main.key, new, rev, main.created, 2)
            require(request(node, "writer", "writer-stale", call=lambda cl, ch: cl.cas(main, fork),
                            revision=rev) is False, "authorized stale CAS admitted")
            read(node, "reader", "reader-new", main.key, current, rev)
            read(node, "foreign", "foreign-unchanged", race.key, race, rev)
            require(denied(lambda: admit(item["p"], item["sources"]["new"], main.witness)),
                    "superseded witness admitted")
            require(denied(lambda: admit(replace(item["p"], independent=False), item["sources"]["new"],
                                        current.witness)), "same-host admission")
            item["current"] = current
            rows.append(dict(case=item["case"].key, node=node, old_main=record(main), old_race=record(race),
                             main=record(current), race=record(race), denied=15, stale_denied=True,
                             authority="NONE", ack_status="UNKNOWN", proposal_issued=False,
                             production_admitted=False))
        require(rev == 19, "final revision")
        for item in cases:
            for node in range(3):
                read(node, "reader", "final-main", item["main"], item["current"], rev)
                read(node, "foreign", "final-race", item["race"], item["old_race"], rev)
        after_policy = [policy(node, "after-policy") for node in range(3)]
        require(after_policy == before_policy, "auth policy changed")
        final_status(cluster, initial, rev)
        for node in range(3):
            cluster.kill(node, "teardown")
    finally:
        cluster.cleanup()
        # Copy only clean public evidence; on any leak, fail and omit raw bytes.
        for name in NAMES:
            path = logdir / (name + ".log")
            if path.exists():
                with path.open("rb") as f:
                    raw = f.read(MAX_LOG + 1)
                require(len(raw) <= MAX_LOG, "log extent")
                clean(raw, confidential)
                write(evidence / path.name, raw)
        for name, raw in (("timeline.jsonl", b"".join(wire(r) + b"\n" for r in timeline)),
                          ("cases.jsonl", b"".join(wire(r) + b"\n" for r in rows)),
                          ("fixtures.json", wire(inputs) + b"\n")):
            clean(raw, confidential)
            write(evidence / name, raw)
    gateway = [r for r in timeline if r["kind"] == "gateway"]
    successes = [r for r in gateway if r["events"][0]["status"] == 200]
    permission = [r for r in gateway if r["events"][0]["status"] == 403]
    exits = [r for r in timeline if r["kind"] == "exit"]
    require(len(rows) == 6 and len(gateway) == 334 and len(successes) == 211 and
            len(permission) == 111 and
            sum(r["stage"] == "no-accept-no-token" for r in permission) == 3 and sum(r["events"][0]["status"] == 400 for r in gateway) == 9 and
            sum(r["events"][0]["status"] == 401 for r in gateway) == 3 and
            sum(r["kind"] == "tls-negative" for r in timeline) == 3 and
            len(exits) == 3 and all(r["exitcode"] == -signal.SIGKILL and r["reason"] == "teardown" for r in exits),
            "RBAC event inventory differs")
    summary = dict(commit=command("git", "rev-parse", "HEAD").decode().strip(), machine=os.uname().machine,
        qualification=QUALIFICATION, release=RELEASE, seeds=len(rows), cluster=cluster.cluster,
        leader=leader, term=initial[0].term, voters=3, auth_revision=before_policy[0],
        genesis_success=12, writer_cas=6, stale_refusals=6, permission_denied=108,
        wrong_password_denied=3, no_token_denied=3, invalid_token_denied=3,
        no_client_certificate_denied=3, gateway_cn_denied=3, no_accept_no_token_denied=3,
        exact_user_list_verified=True, gateway_events=len(gateway), http_success=len(successes),
        final_revision=rev, policy_unchanged=True, production_admitted=False, proposal_issued=False,
        authority="NONE", ack_status="UNKNOWN", independent_domain=False, qualified_backend=False,
        physical_durability=False, rbac_tested=True, restore_tested=False, token_binding_tested=False)
    write(evidence / "summary.json", wire(summary) + b"\n")
    files = sorted(p for p in evidence.iterdir() if p.is_file())
    write(evidence / "sha256.txt", "".join(hashlib.sha256(p.read_bytes()).hexdigest() + "  " + p.name + "\n"
                    for p in files).encode("ascii"))
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    require(sys.platform == "linux" and os.getuid() != 0 and
            os.environ.get("GITHUB_ACTIONS") == "true" and
            os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted", "hosted Linux only")
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--ctl", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    binary, ctl = args.binary.resolve(strict=True), args.ctl.resolve(strict=True)
    require(root in binary.parents and root in ctl.parents and binary.parent == ctl.parent and
            args.output.parent.resolve() == root and not args.output.exists(), "unsafe lab paths")
    args.output.mkdir()
    with tempfile.TemporaryDirectory(prefix="chunkshift-etcd-rbac-", dir=root) as tmp:
        run(binary, ctl, Path(tmp), args.output)
