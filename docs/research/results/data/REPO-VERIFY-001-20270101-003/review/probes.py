if not __debug__:
    raise SystemExit("Run without -O so the review checks are enabled.")
"""Review probes against the event API, no checker import."""
import sys
import pathlib

sys.path.insert(0, str(pathlib.Path("tools/repository-retention-model").resolve()))
import machine
import oracle


def step(lane, prefix):
    state, generate = machine.LANES[lane]
    for event in prefix.split():
        result = dict(generate(state, ""))[event]
        assert oracle.CHECK[lane](state, event, result) is None
        state = result
    return state


def reject(lane, prefix, event, change, expected):
    a = step(lane, prefix)
    legal = dict(machine.LANES[lane][1](a, ""))
    b = change(a, legal)
    answer = oracle.CHECK[lane](a, event, b)
    assert answer == expected, (answer, expected, a, b)
    print(lane, prefix, event, "->", answer)


reject(
    "retire",
    "main.append gc.observe gc.grace store.restart",
    "gc.observe",
    lambda a, d: d["gc.observe"]._replace(mature=True),
    "fresh-grace",
)
reject(
    "repair",
    "worker.intent worker.install side.adopt",
    "worker.publish",
    lambda a, d: a._replace(head="R", phase="swapped"),
    "publication-sibling",
)
reject("lease", "lease.open read.enter", "proof.stored.deny", lambda a, d: a, "failed-witness")
reject("lease", "lease.open read.enter", "read.cancel", lambda a, d: a, "cancel-revocation")
reject("lease", "lease.open read.enter", "lease.close", lambda a, d: a, "busy-close")
reject(
    "repair",
    "worker.intent",
    "worker.collision",
    lambda a, d: d["worker.collision"]._replace(ours=True),
    "positive-ownership",
)
reject(
    "repair",
    "worker.intent",
    "worker.install-error",
    lambda a, d: d["worker.install-error"]._replace(ours=True),
    "positive-ownership",
)
reject(
    "repair",
    "worker.intent",
    "worker.install-error",
    lambda a, d: d["worker.install-error"]._replace(staged=False),
    "source-proof",
)
reject(
    "repair",
    "worker.intent worker.install-stop",
    "repair.return-error",
    lambda a, d: d["repair.return-error"]._replace(public=False),
    "return-move",
)
reject(
    "repair",
    "worker.intent worker.install-stop",
    "repair.return",
    lambda a, d: d["repair.return"]._replace(staged=False),
    "return-move",
)
for event in ("read.cancel", "lease.close", "proof.stored.deny", "proof.frame.deny"):
    state = step("lease", "lease.open read.enter " + event + " writer.swap")
    assert set(dict(machine.session(state, ""))) == {"read.deny"}
    after = dict(machine.session(state, ""))["read.deny"]
    assert (
        after.phase == "closed"
        and after.pinned == -1
        and after.previous[:2] == (state.epoch, state.pinned)
    )
for move in ("worker.install-error", "worker.collision"):
    state = step("repair", "worker.intent " + move)
    assert (
        not state.ours and state.staged and ("repair.return" not in dict(machine.repair(state, "")))
    )
    assert dict(machine.repair(state, ""))["repair.finish"].public == (move == "worker.collision")
state = step(
    "repair", "worker.intent worker.install-stop repair.return-error repair.return repair.stop"
)
assert (
    state.staged
    and not state.public
    and state.ours
    and ("repair.return" not in dict(machine.repair(state, "")))
)
print("owner exits and GC retries passed")
# Systematic wrong-target check, distinct other legal targets from the same
# source. An action label has one unambiguous successor at a given source.
total = 0
for lane, (start, generate) in machine.LANES.items():
    seen = {start}
    stack = [start]
    checks = 0
    survivors = []
    while stack:
        state = stack.pop()
        edges = list(generate(state, ""))
        targets = dict.fromkeys(b for _, b in edges)
        for event, following in edges:
            if following not in seen:
                stack.append(following)
                seen.add(following)
            for candidate in targets:
                if candidate == following:
                    continue
                answer = oracle.CHECK[lane](state, event, candidate)
                checks += 1
                if answer is None:
                    survivors.append((state, event, candidate, following))
    print(lane, len(seen), checks, len(survivors))
    if survivors:
        print("survivors:", survivors[:2])
    assert not survivors
    total += checks
print("wrong-target checks", total)
