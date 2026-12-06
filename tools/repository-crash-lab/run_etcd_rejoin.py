"""R1-C.3c.6c.7d — same old leader restarts using retained data and catches up."""
import argparse
from dataclasses import asdict, replace
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

from run_etcd_failover import Cluster, credentials, RELEASE, NAMES
from run_etcd_witness import command, write, record, denied
from checkpoint_provider import wire
from durable_trust import admit
from durable_trust_corpus import fixture, provision, witnesses, reference_seal
from etcd_witness import Snapshot, bootstrap
from etcd_failover import parse_status
from etcd_rejoin import inventory, rejoined, restart_marker, MAX_LOG_BYTES
from intent_model import InvalidIntent
from recovery_proposal import require
from recovery_proposal_corpus import seeds, requested

QUALIFICATION = "ETCD_MEMBER_REJOIN_ONLY"


class RejoinCluster(Cluster):
    def restart(self, node, retained):
        previous = self.processes[node]
        require(previous.poll() == -signal.SIGKILL, "original process not cut")
        root = self.root / NAMES[node]
        actual = inventory(root)
        self.event("retained-data", node=node, stage="before-restart", entries=actual)
        require(actual == retained, "stopped member data directory changed")
        starts = [r for r in self.timeline if r["kind"] == "start" and r["node"] == node]
        require(len(starts) == 1 and starts[0]["pid"] == previous.pid, "original start differs")
        args = list(starts[0]["argv"])
        idx = args.index("--initial-cluster-state") + 1
        require(args[idx] == "new" and args[args.index("--data-dir") + 1] == str(root), "original args differ")
        args[idx] = "existing"
        with (self.evidence / (NAMES[node] + "-restart.log")).open("xb") as f:
            proc = subprocess.Popen(args, stdout=f, stderr=subprocess.STDOUT, cwd=self.root, close_fds=True)
        self.processes[node] = proc
        self.event("restart", node=node, pid=proc.pid, old_pid=previous.pid, argv=args)
        require(proc.pid not in {r["pid"] for r in self.timeline if r["kind"] == "start"}, "PID reused")

    def rejoin_status(self, node, original, survivors, revision):
        nodes = (0, 1, 2)
        args = [str(self.ctl), "--endpoints=" + ",".join(self.endpoints),
                "--cacert=" + str(self.root / "ca.crt"), "--cert=" + str(self.root / "client.crt"),
                "--key=" + str(self.root / "client.key"), "--dial-timeout=2s", "--command-timeout=2s",
                "--write-out=json", "endpoint", "status"]
        before = [asdict(m) for m in original]
        live = [asdict(m) for m in survivors]
        deadline = time.monotonic() + 60
        for attempt in range(60):
            require(all(p.poll() is None for p in self.processes.values()), "voter exited during rejoin")
            if time.monotonic() >= deadline:
                break
            result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
            require(len(result.stdout) <= 65536 and len(result.stderr) <= 65536, "status extent")
            detail = dict(stage="rejoined", nodes=list(nodes), attempt=attempt, argv=args,
                          stdout=result.stdout.decode("utf-8"), stderr=result.stderr.decode("utf-8"),
                          exitcode=result.returncode, accepted=False)
            try:
                require(result.returncode == 0, "status command failed")
                rows = parse_status(result.stdout, self.endpoints)
                proof = rejoined(before, live, [asdict(m) for m in rows], self.endpoints[node],
                                 before_revision=13, revision=revision)
                detail.update(accepted=True, members=[asdict(m) for m in rows], proof=proof)
            except (InvalidIntent, ValueError) as exc:
                detail["error"] = str(exc)
            self.event("status", **detail)
            if detail["accepted"]:
                # Preserve the cluster and original member map; never adopt new IDs.
                require(all(self.members[i] == rows[i].member for i in nodes) and
                        self.cluster == rows[0].cluster and self.term == rows[0].term,
                        "pinned member map differs")
                return rows, proof
            time.sleep(.2)
        raise InvalidIntent("bounded rejoin agreement timeout")

    def cleanup(self):
        # Original Cluster.cleanup tracks by node. A node has TWO distinct
        # process lifetimes here, so account by PID instead.
        for node, proc in self.processes.items():
            if proc.poll() is None:
                proc.kill()
                code = proc.wait(timeout=30)
                self.event("exit", node=node, pid=proc.pid, reason="cleanup", exitcode=code)
            elif not any(r["kind"] == "exit" and r["pid"] == proc.pid for r in self.timeline):
                self.event("exit", node=node, pid=proc.pid, reason="unexpected", exitcode=proc.returncode)


def run(binary, ctl, root, evidence):
    credentials(root, evidence)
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
    cluster = RejoinCluster(binary, ctl, root, evidence, timeline)
    rev = 1
    try:
        cluster.start()
        initial, old_leader = cluster.status("initial", (0, 1, 2), rev)
        prefix = "/chunkshift-lab/" + cluster.token

        def read(node, stage, key, want, revision):
            actual = cluster.request(node, stage, "range", revision, lambda c, ch: c.read(key))
            require(actual == want, "linearizable seal read differs: " + stage)

        def read_all(stage, nodes, revision, main, race):
            for item in pending:
                for node in nodes:
                    for field in (main, race):
                        snap = item[field]
                        read(node, stage, snap.key, snap, revision)

        for i, case in enumerate(seeds()):
            cp, histories, images, sources = fixture(case)
            p = provision(cp, "independent")
            w = witnesses(p, histories)
            fork = reference_seal(p, 2, histories["fork"][0])
            require(fork != w["new"], "stale negative must differ")
            key = prefix + f"/{i}/main"; race = prefix + f"/{i}/race"
            inputs.append(dict(case=case.key, scope=requested(case).name,
                repository=cp.identity.repository.hex(), ledger=cp.identity.ledger.hex(),
                binding=asdict(cp.binding), suite=cp.suite,
                domains=[p.repository_domain, p.source_domain, p.witness_domain],
                histories={k: v[0].hex() for k, v in histories.items()},
                seals=dict(old=asdict(w["old"]), new=asdict(w["new"]), fork=asdict(fork))))
            olds = []
            for k in (key, race):
                read(old_leader, "before-genesis", k, None, rev)
                rev += 1
                require(cluster.request(old_leader, "genesis", "txn", rev,
                    lambda cl, ch: bootstrap(ch, cluster.cluster, k, w["old"])) is True, "genesis refused")
                old = Snapshot(k, w["old"], rev, rev, 1)
                read(old_leader, "genesis-readback", k, old, rev)
                olds.append(old)
            pending.append(dict(case=case, p=p, w=w, fork=fork, sources=sources,
                                old_main=olds[0], old_race=olds[1]))
        require(rev == 13 and len(pending) == 6, "pre-cut inventory")
        read_all("before-cut-read", (0, 1, 2), rev, "old_main", "old_race")
        before, leader = cluster.status("before-cut", (0, 1, 2), rev, prior=initial)
        require(leader == old_leader, "unexpected election before cut")
        # A committed compare-false transaction advances Raft without any
        # KV write. The original sampled applied index remains the restart
        # floor; the later sample includes the extra nonmutating entry.
        # This avoids conflating the last live index with saved HardState.
        first = pending[0]
        old = first["old_main"]
        wrong_mod = replace(old, revision=old.revision + 1)
        require(cluster.request(old_leader, "pre-cut-raft-barrier", "txn", rev,
            lambda cl, ch: cl.cas(wrong_mod, first["fork"])) is False,
            "nonmutating barrier unexpectedly wrote")
        cut_sample, leader = cluster.status("cut-barrier", (0, 1, 2), rev, prior=before)
        require(leader == old_leader and all(
            m.applied > b.applied and m.committed > b.committed
            for b, m in zip(before, cut_sample)), "Raft barrier did not advance")
        cluster.kill(old_leader, "leader-cut")
        retained = inventory(root / NAMES[old_leader])
        cluster.event("retained-data", node=old_leader, stage="after-cut", entries=retained)
        cluster.request(old_leader, "dead-leader", "range", rev,
                        lambda cl, ch: cl.read(pending[0]["old_main"].key), unavailable=True)
        # Strictly distinguish real connection refusal from arbitrary transport failure.
        require(cluster.timeline[-1]["events"][0]["error"] == "ConnectionRefusedError", "not actual dead endpoint")
        survivors = tuple(i for i in range(3) if i != old_leader)
        after, new_leader = cluster.status("after-cut", survivors, rev, prior=cut_sample,
                                          removed=cluster.endpoints[old_leader])
        read_all("after-cut-read", survivors, rev, "old_main", "old_race")
        for item in pending:
            old = item["old_main"]
            rev += 1
            require(cluster.request(new_leader, "offline-cas", "txn", rev,
                lambda cl, ch: cl.cas(old, item["w"]["new"])) is True, "offline CAS refused")
            item["main"] = Snapshot(old.key, item["w"]["new"], rev, old.created, 2)
        require(rev == 19 and cluster.processes[old_leader].poll() == -signal.SIGKILL, "offline barrier differs")
        read_all("offline-read", survivors, rev, "main", "old_race")
        live, leader = cluster.status("before-restart", survivors, rev, prior=after)
        require(leader == new_leader, "leader changed before restart")
        cluster.restart(old_leader, retained)
        joined, barrier = cluster.rejoin_status(old_leader, cut_sample, live, rev)
        read_all("rejoined-read", (0, 1, 2), rev, "main", "old_race")
        for item in pending:
            # Both operations below go to the restarted member, never a fallback.
            require(cluster.request(old_leader, "stale-main", "txn", rev,
                lambda cl, ch: cl.cas(item["old_main"], item["fork"])) is False, "stale main CAS accepted")
            old = item["old_race"]
            rev += 1
            require(cluster.request(old_leader, "rejoined-cas", "txn", rev,
                lambda cl, ch: cl.cas(old, item["w"]["new"])) is True, "rejoined CAS refused")
            item["race"] = Snapshot(old.key, item["w"]["new"], rev, old.created, 2)
            require(cluster.request(old_leader, "stale-race", "txn", rev,
                lambda cl, ch: cl.cas(old, item["fork"])) is False, "stale race CAS accepted")
            require(denied(lambda: admit(item["p"], item["sources"]["new"], item["old_main"].witness)),
                    "superseded seal admitted")
            require(denied(lambda: admit(replace(item["p"], independent=False),
                    item["sources"]["new"], item["main"].witness)), "same-host admission")
            rows.append(dict(case=item["case"].key, old_main=record(item["old_main"]),
                old_race=record(old), main=record(item["main"]), race=record(item["race"]),
                offline_committed=True, rejoined_cas=True, stale_denied=2, superseded_seal_denied=True,
                production_admitted=False, proposal_issued=False, authority="NONE", ack_status="UNKNOWN"))
        require(rev == 25, "final revision differs")
        read_all("final-read", (0, 1, 2), rev, "main", "race")
        final, leader = cluster.status("final", (0, 1, 2), rev, prior=joined)
        require(leader == new_leader, "unexpected election after rejoin")
        for node in range(3):
            cluster.kill(node, "teardown")
        with (evidence / (NAMES[old_leader] + "-restart.log")).open("rb") as f:
            restart_log = restart_marker(f.read(MAX_LOG_BYTES + 1), asdict(before[old_leader]),
                                         str(root / NAMES[old_leader]), RELEASE)
        cluster.event("restart-log", node=old_leader, proof=restart_log)
    finally:
        cluster.cleanup()
        write(evidence / "timeline.jsonl", b"".join(wire(r) + b"\n" for r in timeline))
        write(evidence / "cases.jsonl", b"".join(wire(r) + b"\n" for r in rows))
        write(evidence / "fixtures.json", wire(inputs) + b"\n")
    gateway = [r for r in timeline if r["kind"] == "gateway"]
    txns = [r for r in gateway if r["operation"] == "txn"]
    ranges = [r for r in gateway if r["operation"] == "range"]
    exits = [r for r in timeline if r["kind"] == "exit"]
    require(len(rows) == 6 and len(gateway) == 218 and len(txns) == 37 and
            sum(json.loads(r["events"][0]["response"]).get("succeeded", False) is True for r in txns) == 24 and
            len(ranges) == 181 and sum(r["events"][0]["status"] == 200 for r in ranges) == 180 and
            len(exits) == 4 and len({r["pid"] for r in exits}) == 4 and
            all(r["exitcode"] == -signal.SIGKILL for r in exits) and
            sorted(r["reason"] for r in exits) == ["leader-cut", "teardown", "teardown", "teardown"],
            "rejoin event inventory differs")
    summary = dict(commit=command("git", "rev-parse", "HEAD").decode().strip(), machine=os.uname().machine,
        qualification=QUALIFICATION, release=RELEASE, seeds=len(rows), cluster=cluster.cluster,
        old_leader=old_leader, new_leader=new_leader, old_term=before[0].term, new_term=joined[0].term,
        initial_voters=3, offline_voters=2, rejoined_voters=3, before_revision=13,
        offline_revision=19, final_revision=rev, genesis_success=12, offline_cas=6, rejoined_cas=6,
        stale_refusals=12, gateway_events=len(gateway), range_success=180, dead_leader_refusal=1,
        rejoin_barrier=barrier, restart_log=restart_log, retained_data_unchanged=True,
        pre_cut_barrier_refusal=1, restart_floor=before[old_leader].applied,
        cut_applied=cut_sample[old_leader].applied,
        production_admitted=False, proposal_issued=False, authority="NONE", ack_status="UNKNOWN",
        independent_domain=False, qualified_backend=False, physical_durability=False,
        lost_reply_tested=False, quorum_loss_tested=False, rejoin_tested=True)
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
    binary = args.binary.resolve(strict=True); ctl = args.ctl.resolve(strict=True)
    require(root in binary.parents and root in ctl.parents and binary.parent == ctl.parent and
            args.output.parent.resolve() == root and not args.output.exists(), "unsafe lab paths")
    args.output.mkdir()
    with tempfile.TemporaryDirectory(prefix="chunkshift-etcd-rejoin-", dir=root) as tmp:
        run(binary, ctl, Path(tmp), args.output)
