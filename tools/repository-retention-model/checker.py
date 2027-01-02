"""Deterministic explicit-state checker, exact state equality, unit-cost events."""

from collections import Counter
import hashlib

import machine
import oracle


# Safety fuses. Exceeding either is a failure, never a partial success.
MAX_STATES = 65_536
MAX_DEPTH = 128

# Exactly one change per negative control. A different first violation fails.
MUTATIONS = {
    "append-repack": {
        "early-ref": "complete-before-visible",
        "blind-cas": "conditional-ref",
        "drop-winner": "rebase-keeps-winner",
        "follow-ref": "reader-snapshot",
        "ignore-reader": "reader-retention",
        "ignore-writer": "writer-retention",
        "last-copy": "last-reachable-copy",
        "skip-grace": "grace",
        "carry-main-grace": "fresh-grace",
        "overwrite-neighbor": "unrelated-write",
        "cancel-no-op": "writer-lifecycle",
        "seal-without-pack": "complete-before-visible",
        "keep-reader": "reader-snapshot",
    },
    "append-compact": {"rewrite-on-compact": "compact-preserves-placement"},
    "retire": {
        "unlink-before-plan": "retirement-authority",
        "inherit-grace": "fresh-grace",
        "inherit-after-restart": "fresh-grace",
        "inherit-plan": "fresh-plan",
        "stale-ticket": "ticket-binding",
        "skip-final-grace": "retirement-grace",
        "restart-no-op": "retirement-lineage",
        "unlink-no-op": "retirement-authority",
        "stale-owner": "receipt-owner",
        "stale-head": "all-heads",
        "stale-sibling": "all-heads",
        "skip-horizon": "retention-depth",
        "skip-sibling": "sibling-retention",
    },
    "repair": {
        "skip-main-check": "publication-parent",
        "skip-sibling-check": "publication-sibling",
        "own-collision": "positive-ownership",
        "erase-winner": "public-winner",
        "false-collision-ack": "collision-conflict",
        "failed-move-claim": "positive-ownership",
        "lost-source-on-error": "source-proof",
        "fake-return": "return-move",
        "failed-return-deletes": "return-move",
        "lose-confirmation": "acknowledgement",
        "cancel-commits": "cancel-before-commit",
        "stop-confirms": "pre-swap-stop",
        "false-abort": "unknown-after-swap",
        "claim-collision": "positive-ownership",
        "forget-history": "historical-adoption",
        "leave-orphan": "orphan-recovery",
        "repeat": "idempotent-recovery",
        "orphan-ack": "lineage-only",
    },
    "lease": {
        "reuse-epoch": "lease-admission",
        "ignore-generation": "proof-identity",
        "ignore-pack": "proof-identity",
        "ignore-digest": "proof-identity",
        "ignore-frame": "proof-identity",
        "ignore-stored": "proof-identity",
        "ignore-epoch": "proof-identity",
        "late-release": "stale-release",
        "early-free": "busy-owner",
        "cancel-hit": "revoked-read",
        "keep-failed": "failed-witness",
        "reuse-failed": "revoked-read",
        "ignore-cancel": "cancel-revocation",
        "ignore-close": "busy-close",
        "release-forget": "proof-lifetime",
    },
    "fence": {"allow-stale": "stale-writer", "allow-wrong-owner": "wrong-owner",
              "same-epoch": "activation-epoch", "forget-parent": "conditional-ref"},
}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def path(parent, index, action):
    reverse = [action]
    while index:
        index, label = parent[index]
        reverse.append(label)
    return list(reversed(reverse))


def challenge(queue, edges, check):
    """Probe postconditions using observed values, without event-specific mutations."""
    fields = queue[0]._fields
    # Distinct real values in discovery order. Two suffice to perturb a
    # preserved field. Never invent invalid type tags or sentinel objects.
    choices = {k: list(dict.fromkeys(getattr(row, k) for row in queue))[:2] for k in fields}
    counts = Counter()

    def reject(kind, altered):
        if not check(before, action, altered):
            raise ValueError(f"{kind} survived {action}: {before} -> {altered}, expected {after}")
        counts[kind] += 1

    for before in queue:
        for action, after in edges(before):
            counts["edges"] += 1
            if after != before:
                reject("noEffect", before)
            for name in fields:
                old, new = getattr(before, name), getattr(after, name)
                if old == new:
                    if len(choices[name]) == 2:
                        left, right = choices[name]
                        reject("spuriousWrite", after._replace(**{name: left if left != new else right}))
                    continue
                reject("lostWrite", after._replace(**{name: old}))
                if name == "jobs":
                    for i, (src, dst) in enumerate(zip(old, new, strict=True)):
                        for part in src._fields:
                            value = getattr(src, part)
                            if value != getattr(dst, part):
                                job = dst._replace(**{part: value})
                                reject("lostJobField", after._replace(jobs=new[:i] + (job,) + new[i + 1:]))
    return dict(counts)


def explore(initial, edges, check, observe, *, cap=MAX_STATES, depth=MAX_DEPTH, probe=False):
    """Expand a FIFO prefix. Check even the edges back to an existing state."""
    ids = {initial: 0}
    queue = [initial]
    parents = [None]
    depths = [0]
    seen = Counter()
    transcript = hashlib.sha256((repr(initial) + "\n").encode("ascii"))
    i = transitions = 0

    def summary(witness=None):
        info = {
            "states": len(queue),
            "fullyExpanded": i,
            "edgesChecked": transitions,
            "maxDiscoveryDepth": depths[-1],
            "transcriptSha256": transcript.hexdigest(),
        }
        if witness is None:
            info["coverage"] = dict(sorted(seen.items()))
        else:
            info["witness"] = witness
        return info

    while i < len(queue):
        before = queue[i]
        previous = None
        for action, after in sorted(edges(before), key=lambda pair: pair[0]):
            require(previous != action, f"ambiguous label {action}")
            previous = action
            transitions += 1
            transcript.update((repr((i, action, after)) + "\n").encode("ascii"))
            violation = check(before, action, after)
            if violation:
                return summary({
                    "violation": violation, "actions": path(parents, i, action),
                    "before": repr(before), "after": repr(after),
                })
            if observe is not None:
                seen[action] += 1
                seen.update(observe(before, action, after))
            if after not in ids:
                require(len(queue) < cap, "state budget exceeded")
                require(depths[i] < depth, "depth budget exceeded")
                ids[after] = len(queue)
                queue.append(after)
                parents.append((i, action))
                depths.append(depths[i] + 1)
        i += 1
    result = summary()
    if probe:
        result["postconditionChecks"] = challenge(queue, edges, check)
        require(result["postconditionChecks"]["edges"] == transitions, "unexamined baseline edges")
    return result


def replay(lane, variant, witness):
    """Reconstruct the exact operation schedule with no search or parent table."""
    state, steps = machine.LANES[lane]
    labels = witness["actions"]
    require(labels, "empty witness")
    for pos, event in enumerate(labels):
        matches = [new for op, new in steps(state, variant) if op == event]
        require(len(matches) == 1, f"cannot replay {event} in {state}")
        after, = matches
        error = oracle.CHECK[lane](state, event, after)
        if pos + 1 == len(labels):
            require(error == witness["violation"] == MUTATIONS[lane][variant], "wrong violation")
            require((repr(state), repr(after)) == (witness["before"], witness["after"]),
                    "witness state mismatch")
        else:
            require(not error, "violation before witness end")
        state = after


def qualify(lane, variant, result):
    witness = result.get("witness")
    if variant:
        require(witness, f"surviving control {lane}/{variant}")
        replay(lane, variant, witness)
    else:
        require(not witness, f"unexpected counterexample {lane}: {witness}")
        expected = oracle.obligations(lane)
        missing = expected - result["coverage"].keys()
        require(not missing, f"missing observations {lane}: {sorted(missing)}")
        require(expected == result["coverage"].keys(), f"unexpected observations {lane}")


def campaign(report):
    """Write each result before checking it, including unexpected witnesses."""
    require(machine.LANES.keys() == oracle.CHECK.keys() == MUTATIONS.keys(), "lane mismatch")
    for lane, (initial, steps) in machine.LANES.items():
        report[lane] = {}
        for variant in ["", *sorted(MUTATIONS[lane])]:
            result = explore(
                initial, lambda s: steps(s, variant), oracle.CHECK[lane],
                None if variant else lambda *edge: oracle.observations(lane, *edge),
                probe=not variant)
            report[lane][variant or "baseline"] = result
            qualify(lane, variant, result)
