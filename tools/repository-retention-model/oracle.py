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


def confined(before, after, *writes):
    """Frame rule. Everything outside the event's write set is immutable."""
    for field, old, new in zip(before._fields, before, after, strict=True):
        if field not in writes and (type(old) is not type(new) or old != new):
            return "unrelated-write"


# Writer phase contracts are independent of how each staged placement
# was built. Reconstruct the expected view only from committed intent.
WRITER_SLOT = {"A": 0, "B": 1, "R": 2, "C": 2}
WORK = {
    "begin": ({"idle"}, "building"),
    "replan": ({"lost"}, "building"),
    "rebase": ({"lost"}, "building"),
    "seal": ({"building"}, "ready"),
    "lose": ({"ready"}, "lost"),
    "cancel": ({"building", "ready", "lost"}, "done"),
    "publish": ({"ready"}, "done"),
}


def writer(before, actor, event, after):
    slot = WRITER_SLOT[actor]
    basis = before.jobs[slot]
    work = after.jobs[slot]
    if event not in WORK or (event in ("replan", "rebase") and (event == "replan") != (actor == "R")):
        return "unknown-event"
    if any(old != new for i, (old, new) in enumerate(zip(before.jobs, after.jobs, strict=True))
           if i != slot):
        return "unrelated-write"
    if event == "publish":
        if before.head != basis.basis or after.head != before.head + actor:
            return "conditional-ref"
        if basis.phase != "ready" or after.index != after.root or after.files & after.root != after.root:
            return "complete-before-visible"
        if actor == "C" and before.root != after.root:
            return "compact-preserves-placement"
    sources, destination = WORK[event]
    if basis.phase not in sources or work.phase != destination:
        return "writer-lifecycle"
    if destination == "building":
        if work.basis != before.head or work.root != membership(before.head):
            return "rebase-keeps-winner"
    elif destination == "done":
        if work.basis or work.root:
            return "writer-lifecycle"
    else:
        intent = membership(basis.basis + actor)
        if actor == "C" and work.root != membership(basis.basis):
            return "compact-preserves-placement"
        if work.basis != basis.basis or work.root != intent:
            return "rebase-keeps-winner"
        if event == "lose" and before.head == basis.basis:
            return "conditional-ref"
        if event == "seal" and after.files != before.files | intent:
            return "complete-before-visible"
    extra = {"publish": ("head", "root", "index"), "seal": ("files",)}
    return confined(before, after, "jobs", *extra.get(event, ()))


def publication(before, action, after):
    failure = receipt(before, action, after, "gc.retire", before.head)
    if failure:
        return failure
    actor, event = action.split(".")
    if before.reader and action != "reader.release" and before.reader != after.reader:
        return "reader-snapshot"
    if actor in WRITER_SLOT:
        failure = writer(before, actor, event, after)
    elif action == "reader.pin":
        if before.reader is not None or after.reader != (before.head, membership(before.head)):
            return "reader-snapshot"
        failure = confined(before, after, "reader")
    elif action in ("reader.read", "reader.release"):
        if not before.reader or (action == "reader.release" and after.reader != ()):
            return "reader-snapshot"
        failure = confined(before, after, "reader")
    elif action == "gc.retire":
        failure = confined(before, after, "ticket", "mature")
    elif action == "gc.grace":
        if before.ticket != before.head or before.mature or not after.mature:
            return "grace"
        failure = confined(before, after, "mature")
    elif action == "gc.unlink":
        if before.reader:
            return "reader-retention"
        if any(job.phase in ("building", "ready", "lost") for job in before.jobs):
            return "writer-retention"
        if not before.mature or before.ticket != before.head:
            return "grace"
        if before.files ^ after.files != 1 or after.files & 1:
            return "last-reachable-copy"
        failure = confined(before, after, "files")
    else:
        return "unknown-event"
    if failure:
        return failure
    if after.root != membership(after.head) or after.index != after.root:
        return "rebase-keeps-winner"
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
    if action == "gc.observe":
        if after.planned:
            return "fresh-plan"
        return confined(before, after, "ticket", "mature", "planned")
    if action == "gc.grace":
        if before.ticket is None or before.mature or not after.mature:
            return "retirement-grace"
        return confined(before, after, "mature")
    if action == "gc.reject":
        if not before.planned or not before.mature or before.ticket == observed:
            return "retirement-authority"
        return confined(before, after)
    if action in ("gc.plan", "gc.unlink"):
        delete = action == "gc.unlink"
        if (not before.present or before.ticket is None or before.planned != delete
                or (after.present, after.planned) != (not delete, not delete)):
            return "retirement-authority"
        if delete and not before.mature:
            return "retirement-grace"
        epoch, primary, sibling = before.ticket
        if epoch != before.epoch:
            return "receipt-owner"
        if (primary, sibling) != (before.main, before.side):
            return "all-heads"
        # Independently mark the retained suffix in both complete histories.
        main = "PQQQ"[:before.main + 1]
        side = "QPQQ"[:before.side + 1]
        if "P" in main[-2:]:
            return "retention-depth"
        if "P" in side[-2:]:
            return "sibling-retention"
        return confined(before, after, "present", "planned")
    field = {"main.append": "main", "store.restart": "epoch", "side.adopt": "side",
             "side.retire": "side", "side.append": "side"}.get(action)
    if field is None:
        return "unknown-event"
    if getattr(after, field) != getattr(before, field) + 1:
        return "retirement-lineage"
    if field == "side" and before.side != {"side.adopt": 0, "side.retire": 1, "side.append": 2}[action]:
        return "retirement-lineage"
    if action == "side.adopt" and not before.present:
        return "sibling-retention"
    return confined(before, after, field)

# Record the only legitimate phase and result classes. No mutation names
# or next-state constructors are part of these contracts.
REPAIR_OUTCOME = {
    "worker.intent": ("intent", "pending"),
    "worker.install": ("installed", "pending"),
    "worker.install-error": ("stopped", "unknown"),
    "worker.install-stop": ("stopped", "unknown"),
    "worker.collision": ("stopped", "conflict"),
    "worker.lose": ("stopped", "conflict"),
    "worker.cancel": ("stopped", "cancelled"),
    "worker.stop": ("stopped", "unknown"),
    "worker.publish": ("swapped", "pending"),
    "worker.ack": ("clean", "confirmed"),
    "worker.lost-ack": ("stopped", "unknown"),
}
INSTALLED = {"worker.install", "worker.install-stop"}


def repair(before, action, after):
    # The history marker is an independent observation of a completed
    # rename. It cannot be acquired from a collision or a failed attempt.
    if after.ours != (before.ours or action in INSTALLED):
        return "positive-ownership"
    if action == "repair.again" and before != after:
        return "idempotent-recovery"
    if before.public and not after.public and not before.ours:
        return "positive-ownership"
    if ("R" in after.head or "Q" in after.sibling) and not after.public:
        return "historical-adoption"
    if after.phase == "clean" and after.public and after.ours and not after.sibling and "R" not in after.head:
        return "orphan-recovery"
    if action.startswith("reconcile."):
        observed = "unknown"
        if "R" in before.head:
            observed = "current" if before.head.endswith("R") else "historical"
        if before.outcome != "unknown" or action != "reconcile." + observed:
            return "lineage-only"
        return confined(before, after)
    if action == "other.append":
        if after.head != before.head + "A" or before.phase in ("swapped", "returned"):
            return "publication-parent"
        return confined(before, after, "head")
    if action in ("side.adopt", "side.retire"):
        if (not before.public or before.phase in ("swapped", "returned")
                or after.sibling != before.sibling + ("Q" if action == "side.adopt" else "-")):
            return "publication-sibling"
        return confined(before, after, "sibling")
    if action == "repair.again":
        return confined(before, after)
    if action in ("repair.return", "repair.return-error"):
        if not (before.intent and before.ours and before.public and not before.staged):
            return "positive-ownership"
        if before.sibling or "R" in before.head:
            return "historical-adoption"
        if action == "repair.return-error":
            return "return-move" if before != after else None
        if after.public or not after.staged or after.phase != "returned":
            return "return-move"
        return confined(before, after, "phase", "staged", "public")
    if action == "repair.stop":
        if before.phase != "returned" or after.phase != "stopped":
            return "return-move"
        return confined(before, after, "phase")
    if action == "repair.finish":
        if after.phase != "clean" or after.staged or after.intent:
            return "idempotent-recovery"
        return confined(before, after, "phase", "staged", "intent")

    if action not in REPAIR_OUTCOME:
        return "unknown-event"
    if (after.phase, after.outcome) != REPAIR_OUTCOME[action]:
        return {"worker.collision": "collision-conflict", "worker.stop": "pre-swap-stop",
                "worker.lost-ack": "unknown-after-swap", "worker.cancel": "cancel-before-commit",
                "worker.ack": "acknowledgement"}.get(action, "positive-ownership")
    effects = ("phase", "outcome")
    if action == "worker.intent":
        if not after.intent or not after.staged:
            return "source-proof"
        return confined(before, after, *effects, "intent", "staged")
    if action in INSTALLED or action in ("worker.install-error", "worker.collision"):
        if not before.intent or not before.staged or after.staged == (action in INSTALLED):
            return "source-proof"
        if after.public != (action != "worker.install-error"):
            return "public-winner"
        return confined(before, after, *effects, "ours", "public", "staged")
    if action == "worker.publish":
        if before.head != "" or after.head != "R" or before.phase != "installed":
            return "publication-parent"
        if before.sibling != "" or after.sibling != before.sibling:
            return "publication-sibling"
        return confined(before, after, *effects, "head")
    if action == "worker.cancel" and after.head != before.head:
        return "cancel-before-commit"
    if action == "worker.ack":
        if before.phase != "swapped" or before.head != "R" or after.intent:
            return "acknowledgement"
        return confined(before, after, *effects, "intent")
    return confined(before, after, *effects)


def session(before, action, after):
    # A busy owner retains the decoder while the right to succeed is
    # revoked. All three terminal errors must close through owner exit.
    if action.startswith("proof."):
        _, kind, answer = action.split(".")
        if kind not in {"exact", "generation", "pack", "digest", "frame", "stored", "old"}:
            return "unknown-event"
        if before.phase != "busy" or answer != ("hit" if kind == "exact" else "deny"):
            return "proof-identity"
        if kind in ("frame", "stored"):
            if after.phase != "failed" or after.pinned != before.pinned:
                return "failed-witness"
            return confined(before, after, "phase")
        return confined(before, after)
    if action == "writer.swap":
        if before.pinned != after.pinned:
            return "reader-snapshot"
        if before.head != 0 or after.head != 1:
            return "conditional-ref"
        return confined(before, after, "head")
    if action == "old.release":
        return "stale-release" if before != after else None
    if action == "lease.open":
        if (before.phase != "closed" or after.epoch != before.epoch + 1
                or after.pinned != before.head or after.phase != "idle"):
            return "lease-admission"
        return confined(before, after, "epoch", "pinned", "phase")
    if action == "lease.close" and before.phase == "busy":
        if before.pinned != after.pinned:
            return "busy-owner"
        if after.phase != "closing":
            return "busy-close"
        return confined(before, after, "phase")
    if action in ("read.deny", "lease.close"):
        allowed = {"idle"} if action == "lease.close" else {"failed", "cancelled", "closing"}
        if before.phase not in allowed or after.phase != "closed" or after.pinned != -1:
            return "revoked-read"
        if after.previous != (before.epoch, before.pinned, "pack", "digest", "frame", "stored"):
            return "proof-lifetime"
        return confined(before, after, "phase", "pinned", "previous")
    if action == "read.cancel":
        if before.phase != "busy" or after.phase != "cancelled" or before.pinned != after.pinned:
            return "cancel-revocation"
    elif action == "read.enter":
        if before.phase != "idle" or after.phase != "busy":
            return "lease-admission"
    elif action == "read.finish":
        if before.phase != "busy" or after.phase != "idle":
            return "revoked-read"
    else:
        return "unknown-event"
    return confined(before, after, "phase")


def fence(before, action, after):
    if action == "old.publish" and (before.epoch, before.owner) != (0, "A"):
        return "stale-writer"
    if action == "other.publish":
        return "wrong-owner"
    if action in ("old.deny", "other.deny", "reader.read"):
        return confined(before, after)
    if action in ("reader.pin", "reader.release"):
        if after.pinned != (before.head if action == "reader.pin" else "-"):
            return "reader-snapshot"
        return confined(before, after, "pinned")
    if action in ("grant.renew", "grant.transfer"):
        if after.epoch != before.epoch + 1:
            return "activation-epoch"
        if after.owner != ("B" if action == "grant.transfer" else before.owner):
            return "wrong-owner"
        return confined(before, after, "owner", "epoch")
    if action in ("old.publish", "new.publish"):
        if after.head != before.head + ("O" if action == "old.publish" else "N"):
            return "conditional-ref"
        if action == "new.publish" and before.epoch != 1:
            return "stale-writer"
        return confined(before, after, "head")
    return "unknown-event"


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
        if action == "repair.finish" and before.staged and before.public and not before.ours:
            yield "preserve-winner"
        if action == "repair.return" and before.outcome == "unknown":
            yield "return-after-stop"
        if action == "repair.again" and before.ours and not before.public:
            yield "repeat-returned"
        if action == "worker.lose" and not before.head and before.sibling:
            yield "sibling-only-loss"
        if action == "worker.lose" and before.head and not before.sibling:
            yield "parent-only-loss"
    if lane == "fence" and action == "old.deny" and not before.head and before.pinned == "":
        yield "same-owner-stale" if before.owner == "A" else "other-owner-stale"
    if lane == "lease":
        if action == "read.deny":
            yield before.phase + "-owner-exit"
        if action == "proof.old.deny" and before.previous[1] == before.pinned:
            yield "same-object-new-lease"
        if action == "proof.exact.hit" and before.pinned != before.head:
            yield "old-pinned-hit"


def obligations(lane):
    """Cover every named baseline event as well as critical combinations."""
    if lane.startswith("append-"):
        third = "R" if lane == "append-repack" else "C"
        writers = "AB" + third
        events = {f"{actor}.{event}" for actor in writers
                  for event in ("begin", "seal", "lose", "cancel", "publish")}
        events.update("order:" + "".join(order) for order in permutations(writers))
        events.update({"A.rebase", "B.rebase", "reader.pin", "reader.read", "reader.release",
                       "historical-read"})
        if third == "R":
            events.update({"R.replan", "gc.retire", "gc.unlink", "gc.grace", "survives-repack"})
        else:
            events.add("C.rebase")
        return events
    return {
        "retire": {"main.append", "side.adopt", "side.retire", "side.append", "store.restart",
                   "gc.observe", "gc.grace", "gc.plan", "gc.reject", "gc.unlink", "fresh-after-restart",
                   "preview-before-grace", "same-head-renewal", "restart-renewal"},
        "repair": set(REPAIR_OUTCOME) | {
            "other.append", "side.adopt", "side.retire", "repair.return", "repair.return-error",
            "repair.stop", "repair.finish", "repair.again", "repeat-returned", "reconcile.current",
            "reconcile.historical", "reconcile.unknown", "sibling-only-loss", "parent-only-loss",
            "preserve-winner", "return-after-stop"},
        "lease": {"writer.swap", "lease.open", "lease.close", "read.enter", "read.cancel", "read.deny",
                  "read.finish", "old.release", "proof.exact.hit", "proof.old.deny", "proof.digest.deny",
                  "proof.pack.deny", "proof.generation.deny", "proof.stored.deny", "proof.frame.deny",
                  "same-object-new-lease", "old-pinned-hit", "failed-owner-exit", "closing-owner-exit",
                  "cancelled-owner-exit"},
        "fence": {"grant.renew", "grant.transfer", "old.publish", "old.deny", "new.publish", "other.deny",
                  "reader.pin", "reader.read", "reader.release", "same-owner-stale", "other-owner-stale"},
    }[lane]
