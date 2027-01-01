"""Safety predicates over observations. No transitions or mutation IDs."""

from itertools import permutations


def membership(history):
    """Derive physical membership from committed intent alone, in log order."""
    locations = {"x": 1}
    for step in history:
        if step == "R":
            locations["x"] = 2
        if step == "A":
            locations["a"] = 4
        if step == "B":
            locations["b"] = 8
    return sum(locations.values())


def receipt(before, action, after, issue_event, vector):
    """No receipt renewal can inherit authority, even at the same heads."""
    if action == issue_event:
        if after.ticket != vector:
            return "ticket-binding"
        if after.mature:
            return "fresh-grace"
    elif after.ticket != before.ticket:
        return "ticket-binding"
    if after.mature and not before.mature and action != "gc.grace":
        return "fresh-grace"


def publication(before, action, after):
    failure = receipt(before, action, after, "gc.retire", before.head)
    if failure:
        return failure
    actor, event = action.split(".")
    if event == "publish":
        job = before.jobs[{"A": 0, "B": 1, "R": 2, "C": 2}[actor]]
        if after.head != before.head + actor or job.basis != before.head:
            return "conditional-ref"
        if job.phase != "ready" or after.index != after.root or after.files & after.root != after.root:
            return "complete-before-visible"
        if actor == "C" and before.root != after.root:
            return "compact-preserves-placement"
    elif (before.head, before.root, before.index) != (after.head, after.root, after.index):
        return "conditional-ref"
    if after.root != membership(after.head):
        return "rebase-keeps-winner"
    if before.reader and action != "reader.release" and before.reader != after.reader:
        return "reader-snapshot"
    if action == "reader.pin" and after.reader != (before.head, membership(before.head)):
        return "reader-snapshot"
    if action == "gc.unlink":
        if before.reader:
            return "reader-retention"
        if any(job.phase in ("building", "ready", "lost") for job in before.jobs):
            return "writer-retention"
        if not before.mature or before.ticket != before.head:
            return "grace"
    if after.files & after.root != after.root:
        return "last-reachable-copy"
    if after.reader:
        head, root = after.reader
        if not after.head.startswith(head) or membership(head) != root or root & after.files != root:
            return "reader-retention"
    for job in after.jobs:
        if job.phase in ("building", "ready", "lost"):
            required = membership(job.basis)
            if not after.head.startswith(job.basis) or required & after.files != required:
                return "writer-retention"


def retirement(before, action, after):
    observed = (before.epoch, before.main, before.side)
    failure = receipt(before, action, after, "gc.observe", observed)
    if failure:
        return failure
    if after.planned and (action == "gc.observe" or (not before.planned and action != "gc.plan")):
        return "fresh-plan"
    if action == "gc.plan" and before.ticket != observed:
        return "ticket-binding"
    if before.present and not after.present:
        if action != "gc.unlink" or before.ticket is None or not before.planned:
            return "retirement-authority"
        if not before.mature:
            return "retirement-grace"
        epoch, primary, sibling = before.ticket
        if epoch != before.epoch:
            return "receipt-owner"
        if (primary, sibling) != (before.main, before.side):
            return "all-heads"
        # Full histories from genesis. Mark the retained suffix independently
        # of the candidate/plan computation. P and Q both contain x.
        main = "PQQQ"[:before.main + 1]
        side = "QPQQ"[:before.side + 1]
        if "P" in main[-2:]:
            return "retention-depth"
        if "P" in side[-2:]:
            return "sibling-retention"


def repair(before, action, after):
    # The initial observation is the genesis pair. Neither a primary
    # append nor a sibling adoption followed by retirement restores it.
    if action == "worker.publish":
        if before.head != "" or after.head != "R" or before.phase != "installed":
            return "publication-parent"
        if before.sibling != "" or after.sibling != before.sibling:
            return "publication-sibling"
    if action == "repair.again" and before != after:
        return "idempotent-recovery"
    if action == "worker.stop" and (after.head != before.head or after.outcome != "unknown"):
        return "pre-swap-stop"
    if action == "worker.cancel" and (after.head != before.head or after.outcome != "cancelled"):
        return "cancel-before-commit"
    if action == "worker.lost-ack" and (after.outcome != "unknown" or after.head != before.head):
        return "unknown-after-swap"
    if action.startswith("reconcile."):
        observed = "unknown"
        if "R" in before.head:
            observed = "current" if before.head.endswith("R") else "historical"
        if action != "reconcile." + observed:
            return "lineage-only"
    if before.public and not after.public and not before.ours:
        return "positive-ownership"
    if ("R" in after.head or "Q" in after.sibling) and not after.public:
        return "historical-adoption"
    if after.phase == "clean" and after.public and after.ours and not after.sibling and "R" not in after.head:
        return "orphan-recovery"


def session(before, action, after):
    if action.startswith("proof."):
        _, kind, answer = action.split(".")
        if before.phase != "busy" or (answer == "hit") != (kind == "exact"):
            return "proof-identity"
        if kind in ("frame", "stored") and (after.phase != "failed" or after.pinned != before.pinned):
            return "failed-witness"
    if action == "read.deny" and (after.phase != "closed" or after.pinned != -1):
        return "revoked-read"
    if action == "old.release" and before != after:
        return "stale-release"
    if action == "lease.close" and before.phase == "busy" and after.pinned != before.pinned:
        return "busy-owner"
    if action == "read.finish" and before.phase != "busy":
        return "revoked-read"
    if action == "lease.open" and (before.phase != "closed" or after.epoch != before.epoch + 1
                                   or after.pinned != before.head):
        return "lease-admission"
    if action == "writer.swap" and before.pinned != after.pinned:
        return "reader-snapshot"


def fence(before, action, after):
    if action == "old.publish" and (before.epoch, before.owner) != (0, "A"):
        return "stale-writer"
    if action == "other.publish":
        return "wrong-owner"
    if action.endswith(".deny") and before != after:
        return "conditional-ref"
    if before.pinned is not None and action != "reader.release" and before.pinned != after.pinned:
        return "reader-snapshot"


CHECK = {"append-repack": publication, "append-compact": publication, "retire": retirement,
         "repair": repair, "lease": session, "fence": fence}


def observations(lane, before, action, after):
    """Non-vacuity obligations for successful graphs."""
    if lane.startswith("append-"):
        if len(after.head) == 3:
            yield "order:" + after.head
        if action == "reader.read" and before.reader[0] != before.head:
            yield "historical-read"
    if lane == "append-repack" and action == "reader.read" and before.reader[1] & 1 and "R" in before.head:
        yield "survives-repack"
    if lane == "retire":
        if action == "gc.unlink" and before.epoch == 1:
            yield "fresh-after-restart"
        if action == "gc.plan" and not before.mature:
            yield "preview-before-grace"
        if action == "gc.observe" and before.planned and before.mature:
            if before.ticket == after.ticket:
                yield "same-head-renewal"
            if before.ticket[0] != before.epoch:
                yield "restart-renewal"
    if lane == "repair":
        if action == "repair.again" and before.ours and not before.public:
            yield "repeat-returned"
        if action == "worker.lose" and not before.head and before.sibling:
            yield "sibling-only-loss"
        if action == "worker.lose" and before.head and not before.sibling:
            yield "parent-only-loss"
    if lane == "fence" and action == "old.deny" and not before.head and before.pinned == "":
        yield "same-owner-stale" if before.owner == "A" else "other-owner-stale"
    if lane == "lease":
        if action == "read.deny" and before.phase == "failed":
            yield "failed-owner-exit"
        if action == "proof.old.deny" and before.previous[1] == before.pinned:
            yield "same-object-new-lease"
        if action == "proof.exact.hit" and before.pinned != before.head:
            yield "old-pinned-hit"


def obligations(lane):
    if lane.startswith("append-"):
        maintenance = "R" if lane == "append-repack" else "C"
        extra = {"R.replan", "gc.unlink", "gc.grace", "survives-repack"} if maintenance == "R" else {"C.rebase"}
        return ({"order:" + "".join(order) for order in permutations("AB" + maintenance)}
                | {"A.rebase", "B.rebase", "historical-read", "reader.release", "B.cancel"} | extra)
    return {
        "retire": {"gc.plan", "gc.reject", "gc.unlink", "fresh-after-restart", "side.retire",
                   "preview-before-grace", "same-head-renewal", "restart-renewal"},
        "repair": {"worker.stop", "worker.ack", "worker.cancel", "worker.lose", "worker.collision", "worker.lost-ack",
                   "repair.return", "repair.stop", "repeat-returned", "reconcile.current",
                   "reconcile.historical", "reconcile.unknown", "sibling-only-loss", "parent-only-loss"},
        "lease": {"same-object-new-lease", "old-pinned-hit", "old.release", "read.cancel",
                  "read.deny", "read.finish", "proof.digest.deny", "proof.pack.deny",
                  "proof.generation.deny", "proof.stored.deny", "proof.frame.deny", "failed-owner-exit"},
        "fence": {"old.publish", "new.publish", "same-owner-stale", "other-owner-stale",
                  "other.deny", "reader.read"},
    }[lane]
