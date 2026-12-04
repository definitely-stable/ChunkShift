"""Exhaustive advisory proposal checks; deterministic synthetic evidence only."""
import argparse
from collections import Counter
from dataclasses import replace
import itertools
import json
from pathlib import Path
import re
import subprocess

from anchor_framing import Identity
from intent_framing import Anchor, encode_history
from intent_model import Binding, InvalidIntent, Kind, Record
from observation_state_space import (CASE_COUNT, Case, SUITES, canonical, cases,
                                     fixtures, require, sha)
from recovery_decision_corpus import reference as decision_reference
from recovery_proposal import Proposal, Scope, Session, Sample, TrustedCheckpoint

VERSION = "recovery-proposal-v1"
QUALIFICATION = "TRUSTED_EVIDENCE_PROPOSAL_MODEL_ONLY"
LEASE = "a1" * 32
OTHER_LEASE = "a2" * 32
REVISION = 7
FLOOR = 10
AXES = ("checkpoint", "lease", "revision", "ordinal", "scope",
        "fresh_revision", "fresh_ordinal")
SCENARIOS = (
    "checkpoint_repo", "checkpoint_ledger", "checkpoint_tx", "checkpoint_pack",
    "checkpoint_digest", "checkpoint_length", "checkpoint_suite", "checkpoint_older",
    "checkpoint_newer", "sample_repo", "sample_ledger", "sample_tx", "sample_pack",
    "sample_digest", "sample_length", "sample_suite", "sample_unstable",
    "fresh_pack_changed", "fresh_ledger_changed", "fresh_lease", "fresh_unstable",
    "revoke", "forged_proposal", "cross_session", "consume_scope", "second_issue",
    "fresh_aba", "fresh_temp_changed", "fresh_anchor_changed",
)
ISSUE_DENIALS = frozenset(SCENARIOS[:17])


def requested(c):
    if c.ledger == "prepared":
        return Scope.REVIEW_PREPARED
    return Scope.REVIEW_ABORT if c.pack == "absent" else Scope.REVIEW_RECONCILE


def setup(c):
    identity, binding, a, l, t, p = fixtures(c.suite)
    suite = 2 if c.suite == "sha256" else 1
    # Provision external checkpoint from independently specified expected
    # history; do not decode or copy observed anchor/ledger bytes.
    records = (Record(Kind.INTENT, binding),)
    if c.ledger == "prepared":
        records += (Record(Kind.PREPARED, binding),)
    _, anchor = encode_history(identity.ledger, records)
    cp = TrustedCheckpoint(identity, binding, suite, anchor)
    sample = Sample(identity, binding, suite, LEASE, REVISION, FLOOR + 1,
                    c.stability == "stable", a[c.anchor], l[c.ledger],
                    t[c.temporary], p[c.pack])
    return cp, sample


def fresh(sample):
    return replace(sample, ordinal=sample.ordinal + 1)


def session(cp):
    return Session(cp, lease_id=LEASE, revision=REVISION, ordinal_floor=FLOOR)


def denied(call):
    try:
        call()
    except InvalidIntent:
        return True
    return False


def exercise(cp, sample, scope, second, *, variant=None):
    s = session(cp)
    try:
        token = s.issue(sample, scope)
    except InvalidIntent:
        require(s.state == "closed" and denied(lambda: s.issue(sample, scope)),
                "failed issue was reusable")
        return dict(issued=False, validated=False, replay_denied=True,
                    authority="NONE", ack_status="UNKNOWN")
    require(s.state == "pending" and token.authority == "NONE", "proposal granted authority")
    original = token
    use_scope = scope
    if variant == "revoke":
        s.revoke()
    elif variant == "forged_proposal":
        token = Proposal(scope)
    elif variant == "cross_session":
        other = session(cp)
        token = other.issue(sample, scope)
    elif variant == "consume_scope":
        use_scope = next(x for x in Scope if x is not scope)
    elif variant == "second_issue":
        require(denied(lambda: s.issue(sample, scope)), "second issue admitted")
    try:
        receipt = s.consume(token, second, use_scope)
    except InvalidIntent:
        validated = False
    else:
        require(receipt.scope is scope and receipt.authority == "NONE" and
                receipt.ack_status == "UNKNOWN", "review receipt granted authority")
        validated = True
    replay_denied = denied(lambda: s.consume(original, fresh(second), scope))
    require(replay_denied and s.state == "closed" and
            denied(lambda: s.issue(sample, scope)), "session reused")
    return dict(issued=True, validated=validated, replay_denied=replay_denied,
                authority="NONE", ack_status="UNKNOWN")


def outcome(issued, validated):
    return dict(issued=issued, validated=validated, replay_denied=True,
                authority="NONE", ack_status="UNKNOWN")


def reference_case(c):
    # Independent accepted decision oracle and exact frozen scope rule.
    eligible = (c.stability == "stable" and c.temporary == "missing" and
                c.anchor == c.ledger and
                ((c.ledger == "intent" and c.pack in ("absent", "exact")) or
                 (c.ledger == "prepared" and c.pack == "exact")))
    require(eligible == decision_reference(c)["decision"]["disposition"].startswith("REVIEW_"),
            "accepted decision coverage drift")
    return eligible


def case_rows():
    for c in cases():
        cp, sample = setup(c)
        scope = requested(c)
        actual = exercise(cp, sample, scope, fresh(sample))
        eligible = reference_case(c)
        require(actual == outcome(eligible, eligible), "case mismatch: " + c.key)
        yield dict(case=c.key, scope=scope.name, **actual)


def seeds():
    for suite in SUITES:
        for history, pack in (("intent", "absent"), ("intent", "exact"), ("prepared", "exact")):
            yield Case(suite, history, history, "missing", "stable", pack)


def matrix_rows():
    for c in seeds():
        cp, sample = setup(c)
        good_scope = requested(c)
        for bits in itertools.product((False, True), repeat=len(AXES)):
            a = dict(zip(AXES, bits))
            chosen = good_scope if a["scope"] else next(x for x in Scope if x is not good_scope)
            initial = replace(sample,
                              lease_id=LEASE if a["lease"] else OTHER_LEASE,
                              revision=REVISION if a["revision"] else REVISION - 1,
                              ordinal=FLOOR + 1 if a["ordinal"] else FLOOR)
            second = replace(initial, revision=initial.revision + (not a["fresh_revision"]),
                             ordinal=initial.ordinal + a["fresh_ordinal"])
            actual = exercise(cp if a["checkpoint"] else None, initial, chosen, second)
            issued = all(bits[:5])
            validated = all(bits)
            require(actual == outcome(issued, validated), "gate product mismatch")
            yield dict(case=c.key, axes=a, **actual)


def change_binding(b, field):
    return replace(b, **{field: b.length + 1 if field == "length" else "ef" * 32})


def changed_checkpoint(cp, field):
    if field == "repo":
        return replace(cp, identity=replace(cp.identity, repository=bytes.fromhex("ef" * 32)))
    if field == "ledger":
        identity = replace(cp.identity, ledger=bytes.fromhex("ef" * 32))
        _, anchor = encode_history(identity.ledger, ())
        return replace(cp, identity=identity, anchor=anchor)
    if field in ("tx", "pack", "digest", "length"):
        return replace(cp, binding=change_binding(cp.binding, "transaction" if field == "tx" else field))
    if field == "suite":
        return replace(cp, suite=3 - cp.suite)
    if field == "older":
        _, anchor = encode_history(cp.identity.ledger, ())
        return replace(cp, anchor=anchor)
    if field == "newer":
        # A later checkpoint may represent an unrelated acknowledged append.
        # Use a valid extension of the independently provisioned history.
        records = (Record(Kind.INTENT, cp.binding),)
        if cp.anchor.count == 2:
            records += (Record(Kind.PREPARED, cp.binding),)
        other = Binding("ee" * 32, "dd" * 32, "cc" * 32, 236)
        _, anchor = encode_history(cp.identity.ledger, records + (Record(Kind.INTENT, other),))
        return replace(cp, anchor=anchor)
    raise ValueError("unknown checkpoint mutation")


def changed_sample(sample, field):
    if field == "repo":
        return replace(sample, identity=replace(sample.identity, repository=bytes.fromhex("ef" * 32)))
    if field == "ledger":
        return replace(sample, identity=replace(sample.identity, ledger=bytes.fromhex("ef" * 32)))
    if field in ("tx", "pack", "digest", "length"):
        return replace(sample, binding=change_binding(sample.binding, "transaction" if field == "tx" else field))
    if field == "suite":
        return replace(sample, suite=3 - sample.suite)
    if field == "unstable":
        return replace(sample, stable_exclusive=False)
    raise ValueError("unknown sample mutation")


def scenario_rows():
    for c in seeds():
        for name in SCENARIOS:
            cp, sample = setup(c)
            second = fresh(sample)
            _, _, anchors, ledgers, temps, packs = fixtures(c.suite)
            if name.startswith("checkpoint_"):
                cp = changed_checkpoint(cp, name.removeprefix("checkpoint_"))
            elif name.startswith("sample_"):
                sample = changed_sample(sample, name.removeprefix("sample_"))
            elif name == "fresh_pack_changed":
                second = replace(second, pack=packs["exact" if c.pack == "absent" else "absent"])
            elif name == "fresh_ledger_changed":
                second = replace(second, ledger=ledgers["empty"])
            elif name == "fresh_lease":
                second = replace(second, lease_id=OTHER_LEASE)
            elif name == "fresh_unstable":
                second = replace(second, stable_exclusive=False)
            elif name == "fresh_aba":
                second = replace(second, revision=REVISION + 1)
            elif name == "fresh_temp_changed":
                second = replace(second, temporary=temps["residual"])
            elif name == "fresh_anchor_changed":
                second = replace(second, current=anchors["empty"])
            actual = exercise(cp, sample, requested(c), second, variant=name)
            require(actual == outcome(name not in ISSUE_DENIALS, False),
                    "scenario mismatch: " + name)
            yield dict(case=c.key, scenario=name, **actual)


def build():
    rows, matrix, scenarios = list(case_rows()), list(matrix_rows()), list(scenario_rows())
    require(len(rows) == CASE_COUNT and len({r["case"] for r in rows}) == CASE_COUNT and
            Counter(Case.parse(r["case"]).suite for r in rows) ==
            Counter({s: CASE_COUNT // 2 for s in SUITES}), "case inventory drift")
    require(len(matrix) == 768 and len(scenarios) == 174 and
            len({(r["case"], tuple(r["axes"].values())) for r in matrix}) == len(matrix) and
            len({(r["case"], r["scenario"]) for r in scenarios}) == len(scenarios),
            "negative inventory drift")
    summary = dict(cases=len(rows), case_issued=sum(r["issued"] for r in rows),
                   case_validated=sum(r["validated"] for r in rows),
                   matrix_cases=len(matrix), matrix_issued=sum(r["issued"] for r in matrix),
                   matrix_validated=sum(r["validated"] for r in matrix),
                   scenarios=len(scenarios), scenario_issued=sum(r["issued"] for r in scenarios),
                   scenario_validated=sum(r["validated"] for r in scenarios),
                   replay_denied=sum(r["replay_denied"] for r in rows + matrix + scenarios),
                   authority="NONE", ack_status="UNKNOWN", physical_replay=False)
    require((summary["case_issued"], summary["case_validated"], summary["matrix_issued"],
             summary["matrix_validated"], summary["scenario_issued"],
             summary["scenario_validated"], summary["replay_denied"]) ==
            (6, 6, 24, 6, 72, 0, 22542), "qualification counters drift")
    return rows, matrix, scenarios, summary


def write_evidence(output, commit):
    require(re.fullmatch(r"[0-9a-f]{40}", commit) is not None, "invalid commit")
    rows, matrix, scenarios, summary = build()
    output.mkdir()
    data = {n: b"".join(canonical(r) for r in records)
            for n, records in (("cases.jsonl", rows), ("matrix.jsonl", matrix),
                               ("scenarios.jsonl", scenarios))}
    for n, b in data.items():
        with (output / n).open("xb") as f:
            f.write(b)
    summary.update(version=VERSION, qualification=QUALIFICATION, commit=commit,
                   hashes={n: sha(b) for n, b in data.items()})
    with (output / "summary.json").open("xb") as f:
        f.write(canonical(summary))
    print(json.dumps(summary, sort_keys=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    write_evidence(args.output, subprocess.check_output(
        ["git", "rev-parse", "HEAD"], text=True).strip())


if __name__ == "__main__":
    main()
