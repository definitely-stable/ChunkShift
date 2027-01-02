if not __debug__:
    raise SystemExit("Run without -O so the review checks are enabled.")
import sys
import hashlib
import json
import pathlib
import heapq
import collections

Path = pathlib.Path
lab = Path("tools/repository-retention-model")
sys.path.insert(0, str(lab.resolve()))
import machine

assert not any(k in sys.modules for k in ("oracle", "checker", "run"))
raw = Path("docs/research/results/data/REPO-VERIFY-001-20270101-003/results.json").read_bytes()
assert (
    hashlib.sha256(raw).hexdigest()
    == "5ccf6f19cc41486bb87f0847331c5806fc303cf02d673b39bc334150227af7de"
)
r = json.loads(raw)
definition = r["definition"].copy()
expect = definition.pop("definitionSha256")
assert (
    hashlib.sha256(
        json.dumps(definition, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    == expect
)
assert set(definition["sourcesSha256"]) == {
    p.name for p in lab.iterdir() if p.suffix in (".md", ".py")
}
for name, hash in definition["sourcesSha256"].items():
    assert hashlib.sha256((lab / name).read_bytes()).hexdigest() == hash
assert set(r["graphs"]) == set(machine.LANES)


# Independent predicates using observable event effects and resource preconditions.
def check(name, a, e, b):
    actor, op, *rest = e.split(".")
    if name.startswith("append"):
        if actor in ("A", "B", "R", "C"):
            k = "AB".find(actor) if actor in "AB" else 2
            if a.jobs[:k] != b.jobs[:k] or a.jobs[k + 1 :] != b.jobs[k + 1 :]:
                return "unrelated-write"
            src, dst = a.jobs[k], b.jobs[k]
            if op == "cancel" and dst.phase != "done":
                return "writer-lifecycle"
            if op == "seal":
                if actor == "C" and src.root != dst.root:
                    return "compact-preserves-placement"
                if dst.root & ~b.files:
                    return "complete-before-visible"
            if op in ("rebase", "replan") and dst.root != a.root:
                return "rebase-keeps-winner"
        if e == "reader.release" and b.reader != ():
            return "reader-snapshot"
        if op == "publish":
            job = a.jobs["AB".find(actor)] if actor in ("A", "B") else a.jobs[-1]
            if job.phase != "ready" or b.index != b.root:
                return "complete-before-visible"
            if job.basis != a.head or b.head != a.head + actor:
                return "conditional-ref"
            if actor == "C" and b.root != a.root:
                return "compact-preserves-placement"
            if actor in ("A", "B") and a.root & ~b.root:
                return "rebase-keeps-winner"
        if a.reader and op != "release" and b.reader != a.reader:
            return "reader-snapshot"
        if e == "gc.unlink":
            if a.reader:
                return "reader-retention"
            if any(j.phase not in ("done", "idle") for j in a.jobs):
                return "writer-retention"
            if a.ticket != a.head or not a.mature:
                return "grace"
        if b.root & ~b.files:
            return "last-reachable-copy"
        assert b.index == b.root and len(set(b.head)) == len(b.head)
        for log, packs in ((b.head, b.root), *((b.reader,) if b.reader else ())):
            expected = (2 if "R" in log else 1) + 4 * ("A" in log) + 8 * ("B" in log)
            assert packs == expected and (b.files & packs) == packs and b.head.startswith(log)
        if e == "reader.pin":
            assert b.reader == (a.head, a.root)
        if e == "gc.retire":
            assert "R" in a.head and b.ticket == a.head
            if b.mature:
                return "fresh-grace"
        else:
            assert a.ticket == b.ticket
        if e == "gc.grace":
            assert a.ticket == a.head and b.mature
    elif name == "retire":
        if e == "store.restart" and b.epoch != a.epoch + 1:
            return "retirement-lineage"
        if e == "gc.plan":
            if a.main - 1 <= 0 <= a.main:
                return "retention-depth"
            if a.side - 1 <= 1 <= a.side:
                return "sibling-retention"
        if e == "gc.unlink":
            if not (a.planned and a.ticket) or b.present:
                return "retirement-authority"
            if not a.mature:
                return "retirement-grace"
            if a.ticket[0] != a.epoch:
                return "receipt-owner"
            if a.ticket[1:] != (a.main, a.side):
                return "all-heads"
            if a.main - 1 <= 0 <= a.main:
                return "retention-depth"
            if a.side - 1 <= 1 <= a.side:
                return "sibling-retention"
            assert a.present and not b.present
        if not b.present:
            assert b.main > 1 and b.side not in (1, 2)
        if e == "gc.observe":
            if b.ticket != (a.epoch, a.main, a.side):
                return "ticket-binding"
            if b.mature:
                return "fresh-grace"
            if b.planned:
                return "fresh-plan"
        else:
            assert a.ticket == b.ticket
        if e == "gc.plan":
            assert (
                a.ticket == (a.epoch, a.main, a.side) and not a.planned and b.planned and a.present
            )
        if e == "gc.grace":
            assert a.ticket and not a.mature and b.mature
        if e != "gc.unlink":
            assert a.present == b.present
    elif name == "repair":
        if e == "worker.cancel" and (b.head != a.head or b.outcome != "cancelled"):
            return "cancel-before-commit"
        if e == "worker.stop" and b.outcome != "unknown":
            return "pre-swap-stop"
        if e == "worker.lost-ack" and b.outcome != "unknown":
            return "unknown-after-swap"
        if e == "repair.again" and a != b:
            return "idempotent-recovery"
        if e == "worker.install-error":
            if b.ours:
                return "positive-ownership"
            if not b.staged:
                return "source-proof"
            assert not b.public and b.intent and b.outcome == "unknown"
        if e == "worker.install-stop":
            assert b.public and b.ours and not b.staged and b.intent and b.outcome == "unknown"
        if e == "repair.return-error" and b != a:
            return "return-move"
        if e == "repair.return":
            if not a.ours:
                return "positive-ownership"
            if a.sibling or "R" in a.head:
                return "historical-adoption"
            assert a.intent and not a.staged and a.public
            if b.public or not b.staged:
                return "return-move"
        if b.phase == "clean" and b.ours and b.public and (not b.sibling and "R" not in b.head):
            return "orphan-recovery"
        if actor == "reconcile" and op != {"R": "current", "RA": "historical"}.get(
            a.head, "unknown"
        ):
            return "lineage-only"
        if e == "worker.publish":
            assert a.phase == "installed" and a.ours and a.public and b.head == "R"
            if a.head:
                return "publication-parent"
            if a.sibling:
                return "publication-sibling"
            assert b.phase == "swapped" and b.sibling == ""
        if e == "worker.lose":
            assert a.head or a.sibling
        if e == "worker.install":
            assert b.ours and b.public and b.phase == "installed"
        if e == "worker.collision":
            if b.ours:
                return "positive-ownership"
            if not b.public:
                return "public-winner"
            if b.outcome != "conflict":
                return "collision-conflict"
            assert b.intent and b.staged
        if e == "worker.ack":
            if b.outcome != "confirmed":
                return "acknowledgement"
            assert b.public and b.head == "R"
        if "R" in b.head or b.sibling:
            assert b.public
    elif name == "lease":
        if actor == "proof":
            if op == "old":
                valid = a.previous == (a.epoch, a.pinned, "pack", "digest", "frame", "stored")
            else:
                valid = op == "exact" and a.phase == "busy"
            if rest != ["hit" if valid else "deny"]:
                return "proof-identity"
            if op in ("frame", "stored"):
                if b != a._replace(phase="failed"):
                    return "failed-witness"
            else:
                assert a == b
        if e == "read.deny":
            if b.phase != "closed" or b.pinned != -1:
                return "revoked-read"
            assert a.phase in ("cancelled", "closing", "failed")
        if a.phase == "failed":
            assert e in ("writer.swap", "read.deny", "old.release")
        if e == "lease.open" and not (b.epoch > a.epoch and b.pinned == a.head):
            return "lease-admission"
        if e == "old.release" and a != b:
            return "stale-release"
        if e == "lease.close" and a.phase == "busy":
            if b.pinned != a.pinned:
                return "busy-owner"
            if b.phase != "closing":
                return "busy-close"
        if (
            e in ("lease.close", "read.deny")
            and b.phase == "closed"
            and b.previous != (a.epoch, a.pinned, "pack", "digest", "frame", "stored")
        ):
            return "proof-lifetime"
        if e == "read.finish" and a.phase != "busy":
            return "revoked-read"
        if e == "read.cancel" and (b.phase != "cancelled" or b.pinned != a.pinned):
            return "cancel-revocation"
        if e == "writer.swap":
            assert a.pinned == b.pinned
    else:
        assert name == "fence"
        if e == "old.publish" and (a.head != "" or a.owner != "A" or a.epoch != 0):
            return "stale-writer"
        if e == "other.publish":
            return "wrong-owner"
        if actor == "grant" and b.epoch != a.epoch + 1:
            return "activation-epoch"
        if e == "new.publish" and (a.epoch != 1 or "N" in a.head or b.head != a.head + "N"):
            return "conditional-ref"
        if op == "deny":
            assert a == b
        if e == "reader.pin":
            assert b.pinned == a.head
        if op not in ("pin", "release"):
            assert a.pinned == b.pinned


checks = collections.Counter()
total = baseedges = mutants = badedges = loops = 0
classes = set()
lens = []
for lane, (start, generator) in machine.LANES.items():
    rows = r["graphs"][lane]
    for variant, expected in rows.items():
        clean = variant == "baseline"
        fault = "" if clean else variant
        # Heap over (length, full ASCII action sequence), no predecessor tree or shared checker code.
        frontier = [(0, (), start)]
        processed = set()
        visited = {start: 0}
        n = 0
        depth = 0
        observations = collections.Counter()
        orders = set()
        witness = None
        digest = hashlib.sha256((repr(start) + "\n").encode())
        while frontier and not witness:
            h, path, a = heapq.heappop(frontier)
            if a in processed:
                continue
            processed.add(a)
            assert visited[a] == len(processed) - 1
            edges = list(generator(a, fault))
            assert len(edges) == len(set(k for k, _ in edges))
            for event, b in sorted(edges):
                n += 1
                observations[event] += 1
                digest.update((repr((visited[a], event, b)) + "\n").encode())
                verdict = check(lane, a, event, b)
                if verdict:
                    witness = {
                        "actions": list(path) + ([event]),
                        "before": repr(a),
                        "after": repr(b),
                        "violation": verdict,
                    }
                    break
                if b not in visited:
                    visited[b] = len(visited)
                    depth = max(depth, h + 1)
                if b not in processed:
                    heapq.heappush(frontier, (h + 1, path + (event,), b))
                if clean:
                    loops += int(a == b)
                    if lane.startswith("append"):
                        if len(b.head) == 3:
                            orders.add(b.head)
                            observations["order:" + b.head] += 1
                        if event == "reader.read" and len(a.reader[0]) < len(a.head):
                            observations["historical-read"] += 1
                    if lane == "retire":
                        if event == "gc.plan" and not a.mature:
                            observations["preview-before-grace"] += 1
                        if event == "gc.unlink" and a.epoch:
                            observations["fresh-after-restart"] += 1
                        if event == "gc.observe" and a.mature and a.planned:
                            if a.ticket == (a.epoch, a.main, a.side):
                                observations["same-head-renewal"] += 1
                            if a.epoch > a.ticket[0]:
                                observations["restart-renewal"] += 1
                    if lane == "repair":
                        if (
                            event == "repair.finish"
                            and a.outcome == "conflict"
                            and a.staged
                            and a.public
                        ):
                            observations["preserve-winner"] += 1
                        if event == "repair.return" and a.outcome == "unknown":
                            observations["return-after-stop"] += 1
                        if event == "worker.lose":
                            if a.head and not a.sibling:
                                observations["parent-only-loss"] += 1
                            if a.sibling and not a.head:
                                observations["sibling-only-loss"] += 1
                        if event == "repair.again" and a.ours and not a.public:
                            observations["repeat-returned"] += 1
                    if lane == "lease":
                        if event == "proof.old.deny" and a.previous[1] == a.pinned:
                            observations["same-object-new-lease"] += 1
                        if event == "proof.exact.hit" and a.head > a.pinned:
                            observations["old-pinned-hit"] += 1
                        if event == "read.deny":
                            observations[a.phase + "-owner-exit"] += 1
                    if lane == "fence" and event == "old.deny" and a.pinned == a.head == "":
                        observations[
                            "same-owner-stale" if a.owner == "A" else "other-owner-stale"
                        ] += 1
                    if (
                        lane == "append-repack"
                        and event == "reader.read"
                        and "R" not in a.reader[0]
                        and "R" in a.head
                    ):
                        observations["survives-repack"] += 1
        assert (
            n == expected["edgesChecked"]
            and len(visited) == expected["states"]
            and depth == expected["maxDiscoveryDepth"]
        )
        assert digest.hexdigest() == expected["transcriptSha256"]
        assert len(processed) - (0 if clean else 1) == expected["fullyExpanded"]
        if clean:
            assert not witness and len(processed) == len(visited)
            assert dict(observations) == expected["coverage"], (
                lane,
                observations,
                expected["coverage"],
            )
            if lane.startswith("append"):
                assert len(orders) == 6
            # Count each postcondition perturbation independently of the project oracle.
            domains = [len(set(column)) for column in zip(*visited)]
            tally = collections.Counter()
            for v in visited:
                for event, target in generator(v, ""):
                    tally["edges"] += 1
                    if target != v:
                        tally["noEffect"] += 1
                    for i, (before, after) in enumerate(zip(v, target)):
                        if before != after:
                            tally["lostWrite"] += 1
                            if v._fields[i] == "jobs":
                                tally["lostJobField"] += sum(
                                    u != w for j, k in zip(before, after) for u, w in zip(j, k)
                                )
                        elif domains[i] > 1:
                            tally["spuriousWrite"] += 1
            assert dict(tally) == expected["postconditionChecks"], (lane, tally)
            checks.update(tally)
            total += len(visited)
            baseedges += n
            print(
                lane,
                len(visited),
                n,
                depth,
                observations["survives-repack"],
                observations["gc.unlink"],
                observations["gc.reject"],
            )
        else:
            assert witness == expected["witness"], (lane, variant, witness, expected["witness"])
            check_state = start
            for event in witness["actions"]:
                check_state = dict(generator(check_state, fault))[event]
            assert repr(check_state) == witness["after"]
            classes.add(witness["violation"])
            lens.append(len(witness["actions"]))
            mutants += 1
            badedges += n
print(total, baseedges, mutants, badedges, loops, len(classes), min(lens), max(lens))

print(checks, sum(checks.values()) - checks["edges"])
