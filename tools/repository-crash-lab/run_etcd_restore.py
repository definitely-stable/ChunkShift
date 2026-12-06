"""R1-C.3c.6c.8b — snapshot rollback on three independent lab cluster incarnations."""
import argparse
from dataclasses import asdict, replace
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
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

from run_etcd_rbac import fingerprint, role_credentials, final_status, no_client_certificate, cas_request
from etcd_restore import (Observation, compare, check, snapshot_digest, status_revision,
                          historical_refusal, FUTURE, COMPACTED, BUMP, MAX_SNAPSHOT)

QUALIFICATION = "ETCD_SNAPSHOT_RESTORE_ONLY"
MAX_LOG = 4 * 1024 * 1024


def execute(timeline, stage, args, confidential, *, expected=0):
    """Bounded subprocess evidence; no password/token in argv."""
    result = subprocess.run([str(x) for x in args], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            timeout=90)
    for raw in (result.stdout, result.stderr):
        require(len(raw) <= 65536, "snapshot command output extent")
        clean(raw, confidential)
    timeline.append(dict(sequence=len(timeline), kind="snapshot-command", stage=stage,
                         argv=[str(x) for x in args], exitcode=result.returncode,
                         stdout=result.stdout.decode("utf-8"), stderr=result.stderr.decode("utf-8")))
    require(result.returncode == expected, "snapshot command failed: " + stage)
    return result.stdout, result.stderr


def restore_args(utl, path, cluster, node, bump):
    initial = ",".join(f"{n}={p}" for n, p in zip(NAMES, cluster.peers))
    args = [utl, "snapshot", "restore", path, "--name", NAMES[node],
            "--data-dir", cluster.root / NAMES[node], "--initial-cluster", initial,
            "--initial-cluster-token", cluster.token, "--initial-advertise-peer-urls", cluster.peers[node]]
    if bump:
        args += ["--bump-revision", str(BUMP), "--mark-compacted"]
    return args


def native_status(cluster, revision):
    rows = final_status(cluster, None, revision)
    cluster.cluster, cluster.term = rows[0].cluster, rows[0].term
    cluster.members = {i: m.member for i, m in enumerate(rows)}
    leader = next(i for i, m in cluster.members.items() if m == rows[0].leader)
    return rows, leader


def run(binary, ctl, utl, root, evidence):
    credentials(root, evidence)
    role_credentials(root, evidence)
    for name, exe, arg, label in (("etcd", binary, "--version", b"etcd Version: "),
                                   ("etcdctl", ctl, "version", b"etcdctl version: "),
                                   ("etcdutl", utl, "version", b"etcdutl version: ")):
        version = command(exe, arg)
        write(evidence / (name + "-version.txt"), version)
        require([line for line in version.splitlines() if line.startswith(label)] ==
                [label + RELEASE.encode("ascii")], "wrong pinned binary version")
    # Keep process logs private until scanned. Never publish raw credentials.
    logdir = root / "logs"
    logdir.mkdir()
    timeline, rows, inputs, cases = [], [], [], []
    cluster = Cluster(binary, ctl, root, logdir, timeline)
    source, source_root, source_timeline = cluster, root, timeline
    clusters = [("source", source)]
    restored_profiles = []
    snapshot_path = source_root / "saved-snapshot.db"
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
                if expect in (FUTURE, COMPACTED):
                    historical_refusal(row["status"], json.loads(row["response"]), expect)
                else:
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
        saved_status = final_status(source, initial, rev)
        execute(source_timeline, "save", [ctl, "--endpoints=" + source.endpoints[leader],
                "--cacert=" + str(root / "ca.crt"), "--cert=" + str(root / "root-native.crt"),
                "--key=" + str(root / "root-native.key"), "--dial-timeout=5s", "--command-timeout=30s",
                "snapshot", "save", snapshot_path], confidential)
        digest = snapshot_digest(snapshot_path)
        raw, _ = execute(source_timeline, "snapshot-status", [utl, "--write-out=json", "snapshot",
                            "status", snapshot_path], confidential)
        metadata = json.loads(raw)
        status_revision(metadata, rev)
        source.event("snapshot-digest", **digest, metadata=metadata)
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
        source_final = final_status(source, initial, rev)
        source_tokens = tokens
        source_leader = leader
        used_clusters = {source.cluster}
        used_members = set(source.members.values())
        used_ports = set(source.endpoints + source.peers)
        require(len(used_members) == 3, "source identity collision")

        # Snapshot contains auth verifier data. Never copy it to evidence.
        # Corrupt only its checksum trailer and require actual etcdutl refusal.
        corrupt = source_root / "corrupt-snapshot.db"
        shutil.copyfile(snapshot_path, corrupt)
        with corrupt.open("r+b") as f:
            f.seek(-1, os.SEEK_END)
            tail = f.read(1)
            f.seek(-1, os.SEEK_END)
            f.write(bytes([tail[0] ^ 1]))
        bad_root = source_root / "corrupt"
        bad_root.mkdir()
        bad_cluster = Cluster(binary, ctl, bad_root, bad_root, [])
        require(denied(lambda: snapshot_digest(corrupt)), "corrupt checksum accepted")
        _, stderr = execute(source_timeline, "corrupt-restore",
                            restore_args(utl, corrupt, bad_cluster, 0, False), confidential, expected=1)
        require(b"expected sha256 " in stderr and b", got " in stderr, "not checksum restore refusal")
        corrupt.unlink()

        for profile, bump in (("plain", False), ("bumped", True)):
            root = source_root / profile
            root.mkdir()
            logs = root / "logs"
            logs.mkdir()
            for p in source_root.iterdir():
                if p.is_file() and p.suffix in (".crt", ".key"):
                    shutil.copyfile(p, root / p.name)
                    (root / p.name).chmod(0o600 if p.suffix == ".key" else 0o644)
            cluster = Cluster(binary, ctl, root, logs, [])
            clusters.append((profile, cluster))
            require(not (set(cluster.endpoints + cluster.peers) & used_ports) and
                    cluster.token != source.token, "restored endpoint/token collision")
            used_ports.update(cluster.endpoints + cluster.peers)
            for node in range(3):
                require(snapshot_digest(snapshot_path) == digest, "snapshot changed before restore")
                _, stderr = execute(cluster.timeline, "restore", restore_args(utl, snapshot_path,
                                    cluster, node, bump), confidential)
                logs_json = [json.loads(line) for line in stderr.splitlines()]
                require(any(row.get("msg") == "restored snapshot" and
                            row.get("data-dir") == str(root / NAMES[node]) for row in logs_json),
                        "missing actual restore completion")
                markers = [row for row in logs_json if row.get("msg") in
                           ("bumping latest revision", "marking revision compacted")]
                if bump:
                    require(len(markers) == 2 and markers[0].get("msg") == "bumping latest revision" and
                            markers[0].get("latest-revision") == 13 and markers[0].get("bump-amount") == BUMP and
                            markers[0].get("new-latest-revision") == 13 + BUMP and
                            markers[1].get("msg") == "marking revision compacted" and
                            markers[1].get("revision") == 13 + BUMP, "revision bump markers differ")
                else:
                    require(not markers, "unexpected plain restore bump")
            require(snapshot_digest(snapshot_path) == digest, "snapshot changed after restore")
            cluster.event("snapshot-digest", **digest, metadata=metadata)
            cluster.start()
            base_rev = 13 + (BUMP if bump else 0)
            restored_initial, restored_leader = native_status(cluster, base_rev)
            require(cluster.cluster not in used_clusters and not (set(cluster.members.values()) & used_members),
                    "restored cluster/member identity reused")
            used_clusters.add(cluster.cluster)
            used_members.update(cluster.members.values())
            tokens = {}
            # New token acquisition only; no source bearer token reused.
            for node in range(3):
                for role in ROLES:
                    reply = request(node, role, "authenticate", "/v3/auth/authenticate",
                                    dict(name=role, password=passwords[role]), authenticated=False)
                    tokens[node, role] = reply["token"]
                body = dict(key=b64(cases[0]["main"].encode()), serializable=False)
                request(node, "writer", "wrong-password", "/v3/auth/authenticate",
                        dict(name="writer", password=wrong_password), authenticated=False, expect=BAD_PASSWORD)
                request(node, "writer", "no-token", "/v3/kv/range", body, authenticated=False, expect=NO_USER)
                request(node, "writer", "no-accept-no-token", "/v3/kv/range", body,
                        authenticated=False, expect=PERMISSION, accept=False)
                request(node, "writer", "invalid-token", "/v3/kv/range", body,
                        authenticated=False, invalid_token=True, expect=BAD_TOKEN)
                request(node, "writer", "gateway-cn-refused", "/v3/kv/range", body,
                        authenticated=False, expect=CN_REJECT, leaf="client")
                no_client_certificate(cluster, node)
            restored_policy = [policy(node, "before-policy") for node in range(3)]
            require(restored_policy == before_policy, "snapshot RBAC differs")
            for item in cases:
                old, current, race = item["old_main"], item["current"], item["old_race"]
                expected = Observation(source.cluster, 19, current)
                check(expected, expected)
                for node in range(3):
                    read(node, "reader", "restored-main", old.key, old, base_rev)
                    read(node, "foreign", "restored-race", race.key, race, base_rev)

                    def pinned(cl, ch):
                        # READ ONLY. A response-time cluster check on a mutating
                        # call could be too late; never send that call.
                        try:
                            Client(ch, source.cluster).read(old.key)
                        except InvalidIntent as exc:
                            require(str(exc) == "wrong pinned cluster", "unexpected pin refusal")
                            return True
                        raise InvalidIntent("original pin admitted restored cluster")
                    require(request(node, "reader", "original-pin-read", call=pinned,
                                    revision=base_rev) is True, "missing original pin refusal")
                    observed = Observation(cluster.cluster, base_rev, old)
                    gates = compare(expected, observed)
                    require(gates == dict(cluster_matches=False, revision_floor=bump,
                                          exact_seal=False, exact_key_state=False),
                            "rollback gate vector differs")
                    require(denied(lambda: check(expected, observed)), "restore observation admitted")
                    require(denied(lambda: check(expected, replace(observed, cluster=source.cluster))),
                            "same-ID simulated rollback admitted")
                    require(denied(lambda: admit(item["p"], item["sources"]["new"], old.witness)),
                            "new source admitted against stale witness")
                    require(denied(lambda: admit(replace(item["p"], independent=False),
                                                item["sources"]["old"], old.witness)),
                            "same-host stale pair admitted")
                    # The accepted trust model admits an exact stale pair under
                    # the false independent-current premise: explicit nonclaim.
                    admit(item["p"], item["sources"]["old"], old.witness)
                    cluster.event("rollback-observation", node=node, case=item["case"].key,
                                  expected_cluster=source.cluster, actual_cluster=cluster.cluster,
                                  expected_revision=19, actual_revision=base_rev, expected=record(current),
                                  observed=record(old), gates=gates, same_id_denied=True,
                                  joint_rollback_model_match=True, production_admitted=False,
                                  authority="NONE", ack_status="UNKNOWN")
            for node in range(3):
                for role in ROLES[1:]:
                    reject(node, role, "admin-escalation", "/v3/auth/user/grant", dict(user=role, role="root"))
                    reject(node, role, "admin-disable", "/v3/auth/disable", {})
            # Repeat every seed-scoped RBAC denial from the source matrix,
            # before any deliberate counterexample mutation on this clone.
            rev = base_rev
            clone_finals = {}
            for i, item in enumerate(cases):
                node = i % 3
                main, race = item["old_main"], item["old_race"]
                new, fork = item["w"]["new"], item["fork"]
                mk, rk = b64(main.key.encode()), b64(race.key.encode())
                reject(node, "reader", "reader-cas", call=lambda cl, ch: cl.cas(main, new))
                reject(node, "writer", "writer-foreign-read", call=lambda cl, ch: cl.read(race.key))
                reject(node, "writer", "writer-foreign-cas", call=lambda cl, ch: cl.cas(race, new))
                reject(node, "foreign", "foreign-main-read", call=lambda cl, ch: cl.read(main.key))
                reject(node, "foreign", "foreign-main-cas", call=lambda cl, ch: cl.cas(main, new))
                reject(node, "reader", "reader-foreign-read", call=lambda cl, ch: cl.read(race.key))
                mixed = cas_request(main, new)
                foreign_put = dict(request_put=dict(key=rk, value=seal(new)))
                reject(node, "writer", "foreign-compare", "/v3/kv/txn",
                       dict(mixed, compare=cas_request(race, new)["compare"]))
                reject(node, "writer", "foreign-success", "/v3/kv/txn",
                       dict(mixed, success=mixed["success"] + [foreign_put]))
                reject(node, "writer", "foreign-failure", "/v3/kv/txn", dict(mixed, failure=[foreign_put]))
                reject(node, "writer", "writer-foreign-delete", "/v3/kv/deleterange", dict(key=rk))
                reject(node, "writer", "writer-foreign-put", "/v3/kv/put", dict(key=rk, value=seal(new)))
                reject(node, "reader", "reader-put", "/v3/kv/put", dict(key=mk, value=seal(new)))
                reject(node, "reader", "reader-delete", "/v3/kv/deleterange", dict(key=mk))
                spanning = dict(key=mk, range_end=b64(race.key.encode() + b"\0"), serializable=False)
                reject(node, "writer", "writer-spanning-range", "/v3/kv/range", spanning)
                reject(node, "reader", "reader-spanning-range", "/v3/kv/range", spanning)
                # Read historical source-final revision BEFORE any clone writes.
                request(node, "reader", "historical-source-revision", "/v3/kv/range",
                        dict(key=mk, serializable=False, revision="19"), expect=COMPACTED if bump else FUTURE)
            for i, item in enumerate(cases):
                node = i % 3
                old = item["old_main"]
                # Explicitly unsafe lab-only negative control: the read above
                # rejected the original cluster pin. Intentionally re-pinned
                # Client has exact old MOD+VALUE and can write the stale fork.
                rev += 1
                require(request(node, "writer", "unsafe-repinned-fork", call=lambda cl, ch:
                    cl.cas(old, item["fork"]), revision=rev) is True, "missing rollback counterexample")
                fork_snap = Snapshot(old.key, item["fork"], rev, old.created, 2)
                clone_finals[old.key] = fork_snap
                require(request(node, "writer", "post-fork-stale", call=lambda cl, ch:
                    cl.cas(old, item["w"]["new"]), revision=rev) is False, "post-fork stale CAS succeeded")
                simulated = Observation(source.cluster, max(19, rev), fork_snap)
                wanted = Observation(source.cluster, 19, item["current"])
                require(fork_snap.witness.generation == wanted.snapshot.witness.generation and
                        compare(wanted, simulated) == dict(cluster_matches=True, revision_floor=True,
                            exact_seal=False, exact_key_state=False) and
                        denied(lambda: check(wanted, simulated)), "equal-generation divergent fork admitted")
                cluster.event("fork-counterexample", case=item["case"].key, fork=record(fork_snap),
                              expected=record(item["current"]), equal_generation_denied=True,
                              authority="NONE", ack_status="UNKNOWN", production_admitted=False)
            require(rev == base_rev + 6, "restore final revision differs")
            for item in cases:
                for node in range(3):
                    read(node, "reader", "final-main", item["main"], clone_finals[item["main"]], rev)
                    read(node, "foreign", "final-race", item["race"], item["old_race"], rev)
            require([policy(node, "after-policy") for node in range(3)] == before_policy,
                    "restored policy changed")
            final_status(cluster, restored_initial, rev)
            for node in range(3):
                cluster.kill(node, "teardown")
            restored_profiles.append(dict(profile=profile, cluster=cluster.cluster,
                members=list(cluster.members.values()), leader=restored_leader,
                initial_revision=base_rev, final_revision=rev, revision_floor_pass=bump))
        # Verify live source remains unchanged after both isolated controls.
        cluster, root, tokens, rev = source, source_root, source_tokens, 19
        for item in cases:
            for node in range(3):
                read(node, "reader", "source-after-restores-main", item["main"], item["current"], rev)
                read(node, "foreign", "source-after-restores-race", item["race"], item["old_race"], rev)
        final_status(source, source_final, 19)
        for node in range(3):
            source.kill(node, "teardown")
    finally:
        for profile, c in reversed(clusters):
            c.cleanup()
        for profile, c in clusters:
            for name in NAMES:
                path = c.evidence / (name + ".log")
                if path.exists():
                    with path.open("rb") as f:
                        raw = f.read(MAX_LOG + 1)
                    require(len(raw) <= MAX_LOG, "log extent")
                    clean(raw, confidential)
                    write(evidence / (profile + "-" + path.name), raw)
            raw = b"".join(wire(r) + b"\n" for r in c.timeline)
            clean(raw, confidential)
            write(evidence / (profile + "-timeline.jsonl"), raw)
        for name, raw in (("cases.jsonl", b"".join(wire(r) + b"\n" for r in rows)),
                          ("fixtures.json", wire(inputs) + b"\n")):
            clean(raw, confidential)
            write(evidence / name, raw)
    require(len(rows) == 6 and len(clusters) == 3 and len(restored_profiles) == 2 and
            len(used_clusters) == 3 and len(used_members) == 9, "restore profile inventory")
    counts = {}
    all_pids = set()
    for profile, c in clusters:
        gateway = [r for r in c.timeline if r["kind"] == "gateway"]
        statuses = {code: sum(r["events"][0]["status"] == code for r in gateway)
                    for code in (200, 400, 401, 403)}
        wanted = {200:247,400:9,401:3,403:111} if profile == "source" else {200:168,400:15,401:3,403:111}
        require(statuses == wanted and len(gateway) == sum(wanted.values()), "restore gateway counts: " + profile)
        require(sum(r["kind"] == "tls-negative" for r in c.timeline) == 3, "missing TLS negative")
        exits = [r for r in c.timeline if r["kind"] == "exit"]
        require(len(exits) == 3 and all(r["exitcode"] == -signal.SIGKILL and r["reason"] == "teardown"
                                       for r in exits), "restore lifecycle differs")
        pids = {r["pid"] for r in exits}
        require(len(pids) == 3 and not (pids & all_pids), "PID reused")
        all_pids.update(pids)
        if profile != "source":
            require(sum(r["kind"] == "rollback-observation" for r in c.timeline) == 18 and
                    sum(r["kind"] == "fork-counterexample" for r in c.timeline) == 6 and
                    sum(r["kind"] == "snapshot-command" for r in c.timeline) == 3,
                    "restore negative evidence missing")
        counts[profile] = len(gateway)
    summary = dict(commit=command("git", "rev-parse", "HEAD").decode().strip(), machine=os.uname().machine,
        qualification=QUALIFICATION, release=RELEASE, seeds=len(rows), source_cluster=source.cluster,
        source_members=list(source.members.values()), source_leader=source_leader, source_revision=19,
        auth_revision=before_policy[0], snapshot_revision=13, snapshot=digest, revision_bump=BUMP,
        profiles=restored_profiles, gateway_counts=counts, gateway_events=sum(counts.values()),
        pinned_read_denials=36, rollback_observations=36, unsafe_repinned_fork_success=12,
        historical_denials=12, corrupt_snapshot_denied=True, source_unchanged=True, policy_unchanged=True,
        production_admitted=False, proposal_issued=False, authority="NONE", ack_status="UNKNOWN",
        independent_domain=False, qualified_backend=False, physical_durability=False,
        rbac_tested=True, restore_tested=True, token_binding_tested=False)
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
    parser.add_argument("--utl", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    binary, ctl, utl = (p.resolve(strict=True) for p in (args.binary, args.ctl, args.utl))
    require(all(root in p.parents for p in (binary, ctl, utl)) and binary.parent == ctl.parent == utl.parent and
            args.output.parent.resolve() == root and not args.output.exists(), "unsafe lab paths")
    args.output.mkdir()
    with tempfile.TemporaryDirectory(prefix="chunkshift-etcd-restore-", dir=root) as tmp:
        run(binary, ctl, utl, Path(tmp), args.output)
