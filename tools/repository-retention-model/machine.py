"""Finite local operation models. No oracle, filesystem, clocks or randomness."""

from typing import NamedTuple


# One valid copy of x in P or Q. P also contains dead data. A and B
# append distinct, single-pack keys. A log prefix is an immutable head.
P, Q, A, B = 1, 2, 4, 8


class Work(NamedTuple):
    phase: str = "idle"
    basis: str = ""
    root: int = 0


class Publication(NamedTuple):
    head: str = ""
    root: int = P
    index: int = P
    files: int = P
    jobs: tuple = (Work(), Work(), Work())
    reader: tuple | None = None  # None before acquisition, () after release
    ticket: str | None = None
    mature: bool = False


def publication(s, variant, maintenance):
    for i, name in enumerate("AB" + maintenance):
        job = s.jobs[i]

        def update(work, **fields):
            return s._replace(jobs=s.jobs[:i] + (work,) + s.jobs[i + 1:], **fields)

        def publish(root, index):
            reader = s.reader
            if variant == "follow-ref" and reader:
                reader = (s.head + name, root)
            return update(Work("done"), head=job.basis + name, root=root, index=index,
                          reader=reader)

        prefix = name + "."
        if job.phase == "idle":
            begun = update(Work("building", s.head, s.root))
            if variant == "overwrite-neighbor" and name == "A":
                begun = begun._replace(jobs=(begun.jobs[0], Work("done"), begun.jobs[2]))
            yield prefix + "begin", begun
        elif job.phase != "done":
            yield prefix + "cancel", s if variant == "cancel-no-op" else update(Work("done"))
            if job.phase == "building":
                pack = {"A": A, "B": B, "R": Q, "C": 0}[name]
                root = (job.root & ~P if name == "R" else job.root) | pack
                if variant == "rewrite-on-compact" and name == "C":
                    root = (root & ~P) | Q
                installed = 0 if variant == "seal-without-pack" else root & ~job.root
                yield prefix + "seal", update(Work("ready", job.basis, root), files=s.files | installed)
                if variant == "early-ref" and name == "A" and job.basis == s.head:
                    yield prefix + "publish", publish(root, s.index)
            elif job.phase == "ready":
                if job.basis == s.head or variant == "blind-cas":
                    yield prefix + "publish", publish(job.root, job.root)
                else:
                    yield prefix + "lose", update(job._replace(phase="lost"))
            else:
                # A stale repack must compute a new plan. Append reruns the
                # operation on the winning root, retaining its own addition.
                root = s.root
                if variant == "drop-winner" and name == "B" and "A" not in job.basis:
                    root &= ~A
                action = "replan" if name == "R" else "rebase"
                yield prefix + action, update(Work("building", s.head, root))

    if s.reader is None:
        yield "reader.pin", s._replace(reader=(s.head, s.root))
    elif s.reader:
        yield "reader.read", s
        yield "reader.release", s if variant == "keep-reader" else s._replace(reader=())

    if "R" not in s.head or not s.files & P:
        return
    if s.ticket != s.head:
        reuse_age = variant == "carry-main-grace" and s.mature
        yield "gc.retire", s._replace(ticket=s.head, mature=reuse_age)
        return
    if not s.mature:
        yield "gc.grace", s._replace(mature=True)
        if variant != "skip-grace":
            return
    if s.reader and not (variant == "ignore-reader" and s.reader[1] & P):
        return
    active = [w for w in s.jobs if w.phase not in ("idle", "done")]
    if active and not (variant == "ignore-writer" and any("R" not in w.basis for w in active)):
        return
    victim = Q if variant == "last-copy" else P
    yield "gc.unlink", s._replace(files=s.files & ~victim)


class Retirement(NamedTuple):
    # Main already replaced P by Q. Its first parent retained P. A sibling
    # can adopt P, retire it, then advance beyond it. Keep two per ref.
    main: int = 1
    side: int = 0
    epoch: int = 0
    ticket: tuple | None = None
    mature: bool = False
    planned: bool = False
    present: bool = True


def retirement(s, variant):
    if s.main < 3:
        yield "main.append", s._replace(main=s.main + 1)
    if s.side < 3 and (s.side or s.present):
        yield ("side.adopt", "side.retire", "side.append")[s.side], s._replace(side=s.side + 1)
    if not s.epoch:
        # Keep a stale copy of the receipt as an adversarial input.
        yield "store.restart", s if variant == "restart-no-op" else s._replace(epoch=1)
    vector = (s.epoch, s.main, s.side)
    # A new observation replaces this worker's one receipt. Even an
    # identical vector must start a fresh grace clock and a fresh plan.
    restarted = s.ticket is not None and s.ticket[0] != s.epoch
    carry = variant == "inherit-grace" or (variant == "inherit-after-restart" and restarted)
    current = s.ticket if s.ticket and variant == "stale-ticket" else vector
    yield "gc.observe", s._replace(ticket=current, mature=carry and s.mature,
                                    planned=variant == "inherit-plan" and s.planned)
    if s.ticket is None:
        return
    if not s.mature:
        yield "gc.grace", s._replace(mature=True)
    # A preview can exist before grace expires. The final exclusive check
    # must independently require grace on the exact receipt.
    if not s.planned:
        if variant == "unlink-before-plan" and s.present and s.mature:
            yield "gc.unlink", s._replace(present=False)
        main_protects = s.main == 1 and variant != "skip-horizon"
        side_protects = s.side in (1, 2) and variant != "skip-sibling"
        if s.present and s.ticket == vector and not main_protects and not side_protects:
            yield "gc.plan", s._replace(planned=True)
        return
    if not s.mature and variant != "skip-final-grace":
        return
    owner, main, side = s.ticket
    if ((owner == s.epoch or variant == "stale-owner")
            and (main == s.main or variant == "stale-head")
            and (side == s.side or variant == "stale-sibling")):
        yield "gc.unlink", s if variant == "unlink-no-op" else s._replace(present=False, planned=False)
    else:
        yield "gc.reject", s


class Repair(NamedTuple):
    phase: str = "building"
    head: str = ""
    sibling: str = ""
    intent: bool = False
    staged: bool = False
    public: bool = False
    # History annotation for the oracle. Never consulted by GC to infer
    # ownership. It is not a receipt or a file in the workspace.
    ours: bool = False
    outcome: str = "pending"


def repair(s, variant):
    # The ref lock spans replacement through acknowledgement. Recovery
    # excludes every writer while materializing a return to private space.
    if s.phase not in ("swapped", "returned"):
        if "A" not in s.head:
            yield "other.append", s._replace(head=s.head + "A")
        if s.public and not s.sibling:
            yield "side.adopt", s._replace(sibling="Q")
        elif s.sibling == "Q":
            yield "side.retire", s._replace(sibling="Q-")

    if s.phase in ("building", "intent", "installed"):
        outcome = "confirmed" if variant == "stop-confirms" else "unknown"
        yield "worker.stop", s._replace(phase="stopped", outcome=outcome)
        head = s.head
        if variant == "cancel-commits" and s.phase == "installed" and not s.head:
            head = "R"
        yield "worker.cancel", s._replace(phase="stopped", outcome="cancelled", head=head)
    if s.phase == "building":
        yield "worker.intent", s._replace(phase="intent", intent=True, staged=True)
    elif s.phase == "intent":
        installed = s._replace(phase="installed", staged=False, public=True, ours=True)
        yield "worker.install", installed
        # A failed move had no effect. Interruption after a complete move
        # leaves the destination installed even without an acknowledgement.
        yield "worker.install-error", s._replace(
            phase="stopped", staged=variant != "lost-source-on-error",
            ours=variant == "failed-move-claim", outcome="unknown")
        yield "worker.install-stop", installed._replace(phase="stopped", outcome="unknown")
        yield "worker.collision", s._replace(
            phase="stopped", public=variant != "erase-winner", ours=variant == "own-collision",
            outcome="confirmed" if variant == "false-collision-ack" else "conflict")
    elif s.phase == "installed":
        # Both ref observations precede construction of the workspace.
        primary_ok = not s.head or variant == "skip-main-check"
        sibling_ok = not s.sibling or variant == "skip-sibling-check"
        if primary_ok and sibling_ok:
            yield "worker.publish", s._replace(phase="swapped", head="R")
        else:
            yield "worker.lose", s._replace(phase="stopped", outcome="conflict")
    elif s.phase == "swapped":
        answer = "unknown" if variant == "lose-confirmation" else "confirmed"
        yield "worker.ack", s._replace(phase="clean", intent=False, outcome=answer)
        answer = "cancelled" if variant == "false-abort" else "unknown"
        yield "worker.lost-ack", s._replace(phase="stopped", outcome=answer)
    elif s.phase == "stopped":
        adopted = s.sibling != "" if variant != "forget-history" else s.sibling == "Q"
        # One validated intent, a stable private directory, atomic rename
        # and a verified public candidate. Never claim a collision winner.
        moved = s.intent and (not s.staged or variant == "claim-collision") and s.public
        if moved and not adopted and "R" not in s.head and variant != "leave-orphan":
            yield "repair.return-error", s._replace(public=variant != "failed-return-deletes")
            yield "repair.return", s._replace(phase="returned", public=False, staged=variant != "fake-return")
        else:
            yield "repair.finish", s._replace(phase="clean", intent=False, staged=False)
    elif s.phase == "returned":
        yield "repair.stop", s._replace(phase="stopped")
        yield "repair.finish", s._replace(phase="clean", intent=False, staged=False)
    else:
        resurrect = variant == "repeat" and s.ours and not s.public
        yield "repair.again", s._replace(public=s.public or resurrect)

    if s.outcome == "unknown":
        if s.head.startswith("R"):
            result = "current" if s.head == "R" else "historical"
        else:
            result = "current" if variant == "orphan-ack" and s.public else "unknown"
        yield "reconcile." + result, s


class Session(NamedTuple):
    head: int = 0
    epoch: int = 0
    pinned: int = -1
    phase: str = "closed"
    previous: tuple | None = None


def session(s, variant):
    # The epoch denotes object/handle lifetime, never a durable counter.
    if s.head == 0:
        yield "writer.swap", s._replace(head=1)
    if s.phase == "closed":
        if s.epoch < 2:
            reuse = variant == "reuse-epoch" and s.epoch > 0
            yield "lease.open", s._replace(epoch=s.epoch if reuse else s.epoch + 1,
                                             pinned=s.head, phase="idle")
        return
    proof = (s.epoch, s.pinned, "pack", "digest", "frame", "stored")
    previous = None if variant == "release-forget" else proof
    closed = s._replace(phase="closed", pinned=-1, previous=previous)
    if s.previous:
        drop = s.previous[0] == proof[0] or variant == "late-release"
        yield "old.release", closed if drop else s
    if s.phase == "idle":
        yield "lease.close", closed
        yield "read.enter", s._replace(phase="busy")
    elif s.phase == "busy":
        yield "read.cancel", s if variant == "ignore-cancel" else s._replace(phase="cancelled")
        closing = s if variant == "ignore-close" else s._replace(phase="closing")
        yield "lease.close", closed if variant == "early-free" else closing
        fields = ("epoch", "generation", "pack", "digest", "frame", "stored")
        probes = {"exact": proof}
        for pos, field in enumerate(fields[1:], 1):
            replacement = 1 - s.pinned if field == "generation" else "other"
            probes[field] = proof[:pos] + (replacement,) + proof[pos + 1:]
        if s.previous:
            probes["old"] = s.previous
        for probe, token in probes.items():
            accept = all(token[i] == proof[i] or variant == "ignore-" + field
                         for i, field in enumerate(fields))
            # A changed admitted frame is a physical read failure. The
            # busy owner must exit even if the decoder has been revoked.
            failed = not accept and probe in ("frame", "stored") and variant != "keep-failed"
            target = s._replace(phase="failed") if failed else s
            yield "proof." + probe + (".hit" if accept else ".deny"), target
        yield "read.finish", s._replace(phase="idle")
    else:
        event = "read.finish" if variant == "cancel-hit" and s.phase == "cancelled" else "read.deny"
        reopen = variant == "reuse-failed" and s.phase == "failed"
        yield event, s._replace(phase="idle") if reopen else closed


class Fence(NamedTuple):
    # Narrow projection of the protected-ref contract. The first owner's
    # candidate was prepared against the initial head before this graph.
    owner: str = "A"
    epoch: int = 0
    head: str = ""
    pinned: str | None = None


def fence(s, variant):
    if s.pinned is None:
        yield "reader.pin", s._replace(pinned=s.head)
    elif s.pinned != "-":
        yield "reader.read", s
        yield "reader.release", s._replace(pinned="-")
    if s.epoch == 0:
        yield "grant.renew", s if variant == "same-epoch" else s._replace(epoch=1)
        yield "grant.transfer", s._replace(owner="B", epoch=1)
    if "O" not in s.head:
        if s.owner == "A" and (s.epoch == 0 or variant == "allow-stale") and not s.head:
            yield "old.publish", s._replace(head="O")
        else:
            yield "old.deny", s
    if s.epoch == 1 and "N" not in s.head:
        # Even with a valid current epoch and parent, the other principal
        # may not submit the new owner's request.
        yield "new.publish", s._replace(head="N" if variant == "forget-parent" else s.head + "N")
        if variant == "allow-wrong-owner":
            yield "other.publish", s._replace(head=s.head + "N")
        else:
            yield "other.deny", s


LANES = {
    "append-repack": (Publication(), lambda s, v: publication(s, v, "R")),
    "append-compact": (Publication(), lambda s, v: publication(s, v, "C")),
    "retire": (Retirement(), retirement),
    "repair": (Repair(), repair),
    "lease": (Session(), session),
    "fence": (Fence(), fence),
}
