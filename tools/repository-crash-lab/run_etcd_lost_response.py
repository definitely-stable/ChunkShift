"""R1-C.3c.6c.7c — committed CAS with an actual undelivered TLS response."""
import argparse
from dataclasses import asdict, replace
import hashlib
import json
import os
from pathlib import Path
import signal
import ssl
import subprocess
import sys
import tempfile
import time

from run_etcd_failover import Cluster, credentials, RELEASE, NAMES
from run_etcd_witness import command, write, tls, record, denied
from checkpoint_provider import wire
from durable_trust import admit
from durable_trust_corpus import fixture, provision, witnesses, reference_seal
from etcd_witness import Channel, Client, Snapshot, bootstrap, header, b64, seal
from etcd_lost_response import Relay, send_once
from intent_model import InvalidIntent
from recovery_proposal import require
from recovery_proposal_corpus import seeds, requested

QUALIFICATION = "ETCD_REAL_LOST_RESPONSE_ONLY"


def observer_credentials(root, evidence):
    command("openssl", "req", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=observer",
            "-keyout", "observer.key", "-out", "observer.csr", cwd=root)
    write(root / "observer.ext", b"extendedKeyUsage=clientAuth\n")
    command("openssl", "x509", "-req", "-in", "observer.csr", "-CA", "ca.crt",
            "-CAkey", "ca.key", "-CAcreateserial", "-out", "observer.crt", "-days", "2",
            "-sha256", "-extfile", "observer.ext", cwd=root)
    command("openssl", "verify", "-CAfile", "ca.crt", "-purpose", "sslclient", "observer.crt", cwd=root)
    write(evidence / "observer.crt", (root / "observer.crt").read_bytes())
    require(fingerprint(root / "observer.crt") != fingerprint(root / "client.crt"), "observer identity collision")


def fingerprint(path):
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(path.read_text(encoding="ascii"))).hexdigest()


def expected_cas(expected, next_witness):
    key = b64(expected.key.encode("ascii"))
    return dict(compare=[dict(key=key, target="MOD", result="EQUAL", mod_revision=str(expected.revision)),
                         dict(key=key, target="VALUE", result="EQUAL", value=seal(expected.witness))],
                success=[dict(request_put=dict(key=key, value=seal(next_witness)))], failure=[])


class LostChannel:
    """Fault-only channel for the unchanged strict Client.cas; never returns a verdict."""
    def __init__(self, cluster, node, expected, observer):
        self.cluster, self.node, self.expected, self.observer = cluster, node, expected, observer
        self.events = []
        self.relay_evidence = None

    def request(self, path, body):
        require(not self.events and path == "/v3/kv/txn" and body == self.expected,
                "fault path must be one exact CAS")
        row = dict(path=path, request=body, status=None, response=None)
        self.events.append(row)
        context = tls(self.cluster.root)
        context.maximum_version = ssl.TLSVersion.TLSv1_2
        relay = Relay(self.cluster.ports[self.node])
        try:
            with relay:
                proof = send_once(relay, context, path, wire(body),
                                  fingerprint(self.cluster.root / (NAMES[self.node] + "-server.crt")),
                                  self.observer)
            row.update(proof)
        finally:
            self.relay_evidence = dict(upstream_port=relay.upstream, relay_port=relay.port,
                                       events=relay.events, error=relay.error)
        raise InvalidIntent("real response unavailable; CAS outcome UNKNOWN")


def observed_read(cluster, node, expected, revision):
    require(cluster.processes[node].poll() is None, "observer member exited")
    events = []
    started = time.monotonic_ns()
    try:
        channel = Channel(cluster.ports[node], tls(cluster.root, leaf="observer"), events)
        actual = Client(channel, cluster.cluster).read(expected.key)
        require(actual == expected and len(events) == 1 and events[0]["status"] == 200,
                "independent committed seal differs")
        h = json.loads(events[0]["response"])["header"]
        _, actual_revision = header(h, cluster.cluster)
        require(actual_revision == revision and int(h["member_id"]) == cluster.members[node]
                and int(h["raft_term"]) == cluster.term,
                "observer endpoint, revision or term differs")
    finally:
        cluster.event("gateway", node=node, stage="independent-observer", operation="range",
                      events=events, observer_leaf="observer", direct_port=cluster.ports[node],
                      observer_sha256=fingerprint(cluster.root / "observer.crt"),
                      started_ns=started, ended_ns=time.monotonic_ns())


def run(binary, ctl, root, evidence):
    credentials(root, evidence)
    observer_credentials(root, evidence)
    for name, exe, arg, label in (("etcd", binary, "--version", b"etcd Version: "),
                                   ("etcdctl", ctl, "version", b"etcdctl version: ")):
        try:
            version = command(exe, arg)
        except subprocess.CalledProcessError as exc:
            write(evidence / (name + "-version.txt"), exc.stdout or b"")
            write(evidence / (name + "-version.stderr.txt"), exc.stderr or b"")
            raise
        write(evidence / (name + "-version.txt"), version)
        require([line for line in version.splitlines() if line.startswith(label)] ==
                [label + RELEASE.encode("ascii")], "wrong pinned binary version: " + name)
    timeline, rows, inputs, pending = [], [], [], []
    cluster = Cluster(binary, ctl, root, evidence, timeline)
    rev = 1
    try:
        cluster.start()
        initial, leader = cluster.status("initial", (0, 1, 2), rev)
        prefix = "/chunkshift-lab/" + cluster.token

        def read(node, stage, key, want, revision):
            actual = cluster.request(node, stage, "range", revision, lambda c, ch: c.read(key))
            require(actual == want, "linearizable seal read differs: " + stage)

        for i, case in enumerate(seeds()):
            cp, histories, images, sources = fixture(case)
            p = provision(cp, "independent")
            w = witnesses(p, histories)
            fork = reference_seal(p, 2, histories["fork"][0])
            require(fork != w["new"], "stale negative must not replay original request")
            key = prefix + f"/{i}/main"
            race = prefix + f"/{i}/race"
            inputs.append(dict(case=case.key, scope=requested(case).name,
                repository=cp.identity.repository.hex(), ledger=cp.identity.ledger.hex(),
                binding=asdict(cp.binding), suite=cp.suite,
                domains=[p.repository_domain, p.source_domain, p.witness_domain],
                histories={k: v[0].hex() for k, v in histories.items()},
                seals=dict(old=asdict(w["old"]), new=asdict(w["new"]), fork=asdict(fork))))
            olds = []
            for k in (key, race):
                read(leader, "before-genesis", k, None, rev)
                rev += 1
                require(cluster.request(leader, "genesis", "txn", rev,
                    lambda cl, ch: bootstrap(ch, cluster.cluster, k, w["old"])) is True, "genesis refused")
                old = Snapshot(k, w["old"], rev, rev, 1)
                read(leader, "genesis-readback", k, old, rev)
                olds.append(old)
            old_main, old_race = olds
            rev += 1
            require(cluster.request(leader, "before-fault-cas", "txn", rev,
                lambda cl, ch: cl.cas(old_main, w["new"])) is True, "pre-fault CAS refused")
            main = Snapshot(key, w["new"], rev, old_main.created, 2)
            pending.append(dict(case=case, p=p, w=w, fork=fork, sources=sources,
                                old_main=old_main, old_race=old_race, main=main))
        require(rev == 19 and len(pending) == 6, "pre-fault inventory")
        for item in pending:
            for node in range(3):
                for name in ("main", "old_race"):
                    snap = item[name]
                    read(node, "before-fault-read", snap.key, snap, rev)
        before, same_leader = cluster.status("before-fault", (0, 1, 2), rev, prior=initial)
        require(same_leader == leader, "leader changed before fault")
        followers = tuple(i for i in range(3) if i != leader)
        for item in pending:
            old = item["old_race"]
            expected_revision = rev + 1
            committed = Snapshot(old.key, item["w"]["new"], expected_revision, old.created, 2)
            observations = []

            def observe():
                # No mutation or repeat CAS in this callback. Two separate
                # mTLS connections bypass the relay and read the actual peers.
                for node in followers:
                    observed_read(cluster, node, committed, expected_revision)
                    observations.append(node)

            lost = LostChannel(cluster, leader, expected_cas(old, committed.witness), observe)
            cluster.event("lost-start", node=leader, case=item["case"].key,
                          request=lost.expected, expected_revision=expected_revision,
                          started_ns=time.monotonic_ns())
            try:
                require(denied(lambda: Client(lost, cluster.cluster).cas(old, committed.witness)),
                        "faulted client returned a normal CAS result")
                require(len(lost.events) == 1 and lost.events[0]["status"] is None and
                        lost.events[0]["response"] is None and "relay" in lost.events[0] and
                        observations == list(followers), "missing real response/observer proof")
                require(all(proc.poll() is None for proc in cluster.processes.values()), "voter died during fault")
            finally:
                cluster.event("gateway", node=leader, stage="lost-response", operation="txn",
                              events=lost.events, relay_evidence=lost.relay_evidence)
            rev = expected_revision  # observed state, not the lost client's ACK
            item["race"] = committed
            # Distinct candidate, not replay of the unknown mutation.
            require(cluster.request(leader, "stale-fork", "txn", rev,
                lambda cl, ch: cl.cas(old, item["fork"])) is False, "stale fork accepted")
            require(denied(lambda: admit(replace(item["p"], authenticated_current=False),
                    item["sources"]["old"], old.witness)), "untrusted cached source/witness admitted")
            require(denied(lambda: admit(item["p"], item["sources"]["new"], old.witness)),
                    "superseded witness admitted against new source")
            require(denied(lambda: admit(replace(item["p"], independent=False),
                    item["sources"]["new"], committed.witness)), "same-host trust admitted")
            rows.append(dict(case=item["case"].key, old_main=record(item["old_main"]),
                main=record(item["main"]), old_race=record(old), race=record(committed),
                client_verdict="UNKNOWN", observer_committed=True, observer_nodes=list(followers),
                stale_fork_denied=True, cached_pair_denied=True, stale_witness_denied=True,
                same_host_denied=True, proposal_issued=False, production_admitted=False,
                authority="NONE", ack_status="UNKNOWN"))
        require(rev == 25, "final revision differs")
        for item in pending:
            for node in range(3):
                for name in ("main", "race"):
                    snap = item[name]
                    read(node, "final-read", snap.key, snap, rev)
        final, same_leader = cluster.status("final", (0, 1, 2), rev, prior=before)
        require(same_leader == leader and final[0].term == before[0].term, "leadership changed")
        for node in range(3):
            cluster.kill(node, "teardown")
    finally:
        cluster.cleanup()
        write(evidence / "timeline.jsonl", b"".join(wire(r) + b"\n" for r in timeline))
        write(evidence / "cases.jsonl", b"".join(wire(r) + b"\n" for r in rows))
        write(evidence / "fixtures.json", wire(inputs) + b"\n")
    gateway = [r for r in timeline if r["kind"] == "gateway"]
    lost = [r for r in gateway if r["stage"] == "lost-response"]
    ranges = [r for r in gateway if r["operation"] == "range"]
    txns = [r for r in gateway if r["operation"] == "txn" and r["stage"] != "lost-response"]
    acknowledged = sum(json.loads(r["events"][0]["response"]).get("succeeded", False) is True for r in txns)
    exits = [r for r in timeline if r["kind"] == "exit"]
    require(len(rows) == 6 and len(gateway) == 138 and len(lost) == 6 and
            len(ranges) == 108 and all(r["events"][0]["status"] == 200 for r in ranges) and
            len(txns) == 24 and acknowledged == 18 and
            sum(r["stage"] == "independent-observer" for r in ranges) == 12 and
            len(exits) == 3 and all(r["reason"] == "teardown" and r["exitcode"] == -signal.SIGKILL for r in exits),
            "final event inventory differs")
    summary = dict(commit=command("git", "rev-parse", "HEAD").decode().strip(), machine=os.uname().machine,
        qualification=QUALIFICATION, release=RELEASE, seeds=len(rows), cluster=cluster.cluster,
        leader=leader, term=before[0].term, voters=3, before_revision=19, final_revision=rev,
        genesis_success=12, pre_fault_cas=6, lost_responses=6, observer_committed=6, observer_reads=12,
        unknown_client_cas=6, stale_fork_refusals=6, gateway_events=len(gateway), range_success=108,
        proposal_issued=False, production_admitted=False, authority="NONE", ack_status="UNKNOWN",
        independent_domain=False, qualified_backend=False, physical_durability=False,
        lost_reply_tested=True, quorum_loss_tested=False, rejoin_tested=False, tls_fault_profile="TLSv1.2")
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
    binary = args.binary.resolve(strict=True)
    ctl = args.ctl.resolve(strict=True)
    require(root in binary.parents and root in ctl.parents and binary.parent == ctl.parent and
            args.output.parent.resolve() == root and not args.output.exists(), "unsafe lab paths")
    args.output.mkdir()
    with tempfile.TemporaryDirectory(prefix="chunkshift-etcd-lost-response-", dir=root) as tmp:
        run(binary, ctl, Path(tmp), args.output)
