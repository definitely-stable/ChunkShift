"""Frozen bounded experiment population. No candidate imports."""
from resource_fencing_oracle import initial, expected, invariant

QUALIFICATION = "PHYSICAL_PROTECTED_REF_SQLITE_BASELINE_ONLY"
NONCLAIMS = dict(authority="NONE", ack_status="UNKNOWN", production_admitted=False,
                 power_loss_qualified=False, independent_rollback_protection=False,
                 lease_lifetime_qualified=False, production_fencing=False,
                 authenticated_owner_assumed=True, complete_view_assumed=True)


def req(owner="A", epoch=1, op="opA", ref="g0", revision=0, candidate="gA"):
    return dict(scope="repo/ref/main", owner=owner, epoch=epoch, op=op,
                expected_ref=ref, expected_revision=revision, candidate=candidate)


def command(mode, arg):
    return dict(mode=mode, arg=arg)


def step(label, mode, arg, kind="call", phase=None):
    return dict(label=label, kind=kind, commands=[command(mode, arg)], phase=phase)


def pair(label, kind, a, b):
    return dict(label=label, kind=kind, commands=[command("normal", a), command("normal", b)], phase=None)


def setup(two=False):
    out = [step("activate-a", "activate", "A"), step("prepare-a", "prepare", "gA")]
    if two:
        out.append(step("prepare-b", "prepare", "gB"))
    return out


def plan():
    a, b = req(), req(op="opB", candidate="gB")
    sequence = [
        step("absent", "reconcile", a),
        step("not-dispatched", "normal", a, "not-dispatched"),
        step("invalid-epoch-bool", "normal", dict(a, epoch=True), "invalid"),
        step("invalid-revision-float", "normal", dict(a, expected_revision=0.0), "invalid"),
        step("invalid-scope", "normal", dict(a, scope="foreign"), "invalid"),
        step("invalid-extra", "normal", dict(a, extra=0), "invalid"),
        *setup(True),
        step("prepare-reuse", "prepare", "gA"),
        step("wrong-ref", "normal", dict(a, expected_ref="gB")),
        step("wrong-revision", "normal", dict(a, expected_revision=1)),
        step("commit-a", "normal", a),
        step("exact-history", "reconcile", a),
        step("changed-binding", "reconcile", dict(a, owner="B")),
        step("duplicate-op", "normal", dict(a, owner="B")),
        step("wrong-parent", "normal", req(op="opB", ref="gA", revision=1, candidate="gB")),
        step("same-owner-activate", "activate", "A"),
        step("stale-epoch", "normal", b),
        step("activation-cap", "activate", "B"),
    ]
    two = [*setup(), step("commit-a", "normal", a),
           step("prepare-b-new-parent", "prepare", "gB"),
           step("commit-b-same-epoch", "normal", req(op="opB", ref="gA", revision=1, candidate="gB")),
           step("historic-a-not-current", "reconcile", a)]
    activate = [*setup(), step("activate-b", "activate", "B"),
                step("old-owner", "normal", a),
                step("new-owner", "normal", req(owner="B", epoch=2)),
                step("history-new-owner", "reconcile", req(owner="B", epoch=2))]
    race = [*setup(True), pair("race", "race", a, b),
            step("reconcile-a", "reconcile", a), step("reconcile-b", "reconcile", b)]
    busy = [*setup(True), pair("busy", "busy", a, b),
            step("reconcile-b", "reconcile", b)]
    result = dict(sequence=sequence, two=two, activation=activate, race=race, busy=busy)
    for phase in ("after-ref", "after-record", "after-commit"):
        result["publish-" + phase] = [*setup(), step("cut", "normal", a, "kill", phase),
                                      step("reconcile", "reconcile", a)]
    for phase in ("after-grant", "after-commit"):
        result["activate-" + phase] = [*setup(), step("cut", "activate", "B", "kill", phase),
                                       step("old-owner-request", "normal", a)]
    return result


def evaluate(before, spec, statuses):
    """Logical expectation for a full observation, independent of SQLite."""
    invariant(before)
    kind = spec["kind"]
    commands = spec["commands"]
    if kind == "invalid":
        assert statuses == ["DENIED"]
        return before
    if kind == "not-dispatched":
        assert statuses == ["UNKNOWN"]
        return before
    if kind == "kill":
        assert statuses == ["UNKNOWN"]
        cmd = commands[0]
        after, status = expected(before, cmd["mode"], cmd["arg"])
        assert status in ("MODEL_COMMITTED", "ACTIVATED")
        return after if spec["phase"] == "after-commit" else before
    if kind == "busy":
        assert statuses == ["MODEL_COMMITTED", "UNKNOWN"]
        after, status = expected(before, "normal", commands[0]["arg"])
        assert status == "MODEL_COMMITTED"
        return after
    if kind == "race":
        assert sorted(statuses) == ["CONFLICT", "MODEL_COMMITTED"]
        winner = statuses.index("MODEL_COMMITTED")
        order = (winner, 1-winner)
    else:
        order = (0,)
    after = before
    for i in order:
        cmd = commands[i]
        after, status = expected(after, cmd["mode"], cmd["arg"])
        assert statuses[i] == status, (spec, statuses, status)
    invariant(after)
    return after
