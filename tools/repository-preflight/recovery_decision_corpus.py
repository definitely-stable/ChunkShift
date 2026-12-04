"""Exhaustive finite decision evidence; no physical recovery or authority."""
import argparse
from collections import Counter
import itertools
import json
from pathlib import Path
import re
import subprocess

from integrated_pack_observation import Result, Verdict, observe
from reconciliation_observation import Observation
from intent_model import InvalidIntent
from observation_state_space import (Case, CASE_COUNT, SUITES, canonical, cases,
                                     expected, fixtures, require, sha, witnesses)
from observation_transition_graph import build as graph_build
from recovery_decision import Disposition, decide

VERSION = "recovery-decision-v1"
QUALIFICATION = "RECOVERY_DECISION_CONTRACT_ONLY"
COUNTS = {
    "HOLD_UNCERTAIN": 15668, "HOLD_PAIR": 5760, "HOLD_CONFLICT": 108,
    "HOLD_LIMIT": 8, "HOLD_INVALID": 24, "HOLD_UNVERIFIED": 8,
    "HOLD_UNOWNED": 8, "HOLD_UNREGISTERED": 4, "NO_INTENT_OBSERVED": 4,
    "REVIEW_ABORT": 2, "REVIEW_RECONCILE": 2, "HOLD_PREPARED_MISSING": 2,
    "REVIEW_PREPARED": 2,
}


def decision_row(d):
    return dict(disposition=d.disposition.name, authority=d.authority,
                ack_status=d.ack_status)


def evaluate(c, *, policy=decide):
    identity, binding, a, l, t, p = fixtures(c.suite)
    observation = observe(identity, a[c.anchor], l[c.ledger], t[c.temporary],
                          binding, p[c.pack], stable_exclusive=c.stability == "stable")
    d = policy(observation)
    require(d.pair is observation.pair and d.verdict is observation.verdict,
            "decision discarded observation reason")
    return dict(case=c.key, observation=[observation.pair.name,
                observation.verdict.name, observation.authority],
                decision=decision_row(d))


def reference(c):
    """Separate case-axis oracle. No calls to observe(), decide() or their tables.

    The observation triple is the accepted #572 oracle. Derive disposition
    from that pair classification and original axes, not Verdict -> Decision.
    """
    obs = expected(c)
    if obs[0] != "EXACT_OBSERVED_ONLY":
        disposition = ("HOLD_UNCERTAIN" if c.stability == "unstable" or
                       "unavailable" in (c.anchor, c.ledger, c.temporary)
                       else "HOLD_PAIR")
    elif c.ledger in ("tx-conflict", "pack-conflict"):
        disposition = "HOLD_CONFLICT"
    elif c.pack == "absent":
        if c.ledger == "intent":
            disposition = "REVIEW_ABORT"
        elif c.ledger == "prepared":
            disposition = "HOLD_PREPARED_MISSING"
        else:
            disposition = "NO_INTENT_OBSERVED"
    elif c.pack == "exact":
        if c.ledger == "intent":
            disposition = "REVIEW_RECONCILE"
        elif c.ledger == "prepared":
            disposition = "REVIEW_PREPARED"
        else:
            disposition = "HOLD_UNREGISTERED"
    elif c.pack in ("foreign-id", "foreign-content", "foreign-suite",
                    "foreign-length", "stale-receipt", "wrong-receipt-suite"):
        disposition = "HOLD_CONFLICT"
    elif c.pack in ("empty-rejected", "prefix-rejected", "rejected"):
        disposition = "HOLD_INVALID"
    else:
        disposition = {
            "unavailable": "HOLD_UNCERTAIN", "oversized": "HOLD_LIMIT",
            "unverified": "HOLD_UNVERIFIED", "unowned": "HOLD_UNOWNED",
        }[c.pack]
    return dict(case=c.key, observation=list(obs), decision=dict(
        disposition=disposition, authority="NONE", ack_status="UNKNOWN"))


def validate_rows(rows):
    counts, suites = Counter(), Counter()
    for c, row in itertools.zip_longest(cases(), rows):
        require(c is not None and row is not None, "case inventory extent differs")
        require(row == reference(c), "decision mismatch: " + c.key)
        counts[row["decision"]["disposition"]] += 1
        suites[c.suite] += 1
    require(dict(counts) == COUNTS and set(counts) == {d.name for d in Disposition}
            and sum(counts.values()) == CASE_COUNT and
            suites == Counter({s: CASE_COUNT // 2 for s in SUITES}),
            "decision coverage differs")
    return dict(cases=CASE_COUNT, dispositions=dict(counts), suites=dict(suites))


def structural_matrix():
    """Exhaust all enum pairs, including impossible combinations.

    Validity here is structural only: it is not evidence that a pair was
    produced by the observer or that any physical facts are trustworthy.
    """
    rows = []
    for pair, verdict in itertools.product(Observation, Verdict):
        valid = ((pair.name == "EXACT_OBSERVED_ONLY") !=
                 (verdict.name == "PAIR_NOT_EXACT"))
        try:
            d = decide(Result(pair, verdict))
        except InvalidIntent:
            require(not valid, "valid structural pair refused")
            rows.append(dict(pair=pair.name, verdict=verdict.name, accepted=False))
        else:
            require(valid and d.pair is pair and d.verdict is verdict and
                    d.authority == "NONE" and d.ack_status == "UNKNOWN",
                    "invalid structural pair admitted")
            rows.append(dict(pair=pair.name, verdict=verdict.name, accepted=True,
                             decision=decision_row(d)))
    require(len(rows) == 182 and sum(r["accepted"] for r in rows) == 25,
            "structural matrix drift")
    return rows


def provenance_rows(by_case):
    rows = []
    for w in witnesses():
        r = by_case[w["case"]]
        require(w["result"] == r["observation"], "provenance observation drift")
        rows.append(dict(**w, decision=r["decision"]))
    require(len(rows) == 10, "provenance extent drift")
    for suite in SUITES:
        v = {r["origin"]: r for r in rows if r["suite"] == suite}
        for left, right in (("before-ack", "after-ack"),
                            ("before-append", "hypothetical-joint-rollback")):
            a, b = v[left], v[right]
            require(a["case"] == b["case"] and a["result"] == b["result"] and
                    a["decision"] == b["decision"] and
                    a["ack_returned"] != b["ack_returned"] and
                    a["decision"]["ack_status"] == "UNKNOWN",
                    "ACK provenance conflated")
    return rows


def graph_rows(by_case):
    nodes, edges, cuts, summary = graph_build()
    require(len(nodes) == 133 and len(edges) == 173 and len(cuts) == 4 and
            summary["authority"] == "NONE", "accepted graph drift")
    rows = []
    for node in nodes:
        for o in node["observations"]:
            r = by_case[o["case"]]
            require(r["observation"] == o["result"], "graph observation drift")
            rows.append(dict(node=node["id"], suite=o["suite"], case=o["case"],
                             prior_ack_count=node["state"]["ack_count"],
                             prior_preparation_returned=node["state"]["preparation_returned"],
                             decision=r["decision"]))
    require(len(rows) == 154 and len({r["case"] for r in rows}) == 30,
            "graph projection extent drift")
    before, after = cuts[2:]
    a = [r for r in rows if r["node"] == before["node"]]
    b = [r for r in rows if r["node"] == after["node"]]
    require(len(a) == len(b) == 2 and
            [(r["case"], r["decision"]) for r in a] ==
            [(r["case"], r["decision"]) for r in b] and
            all(r["prior_ack_count"] == 1 for r in a) and
            all(r["prior_ack_count"] == 2 for r in b),
            "graph ACK provenance conflated")
    return rows


def build():
    rows = [evaluate(c) for c in cases()]
    summary = validate_rows(rows)
    by_case = {r["case"]: r for r in rows}
    require(len(by_case) == CASE_COUNT, "duplicate case")
    matrix = structural_matrix()
    provenance = provenance_rows(by_case)
    projections = graph_rows(by_case)
    summary.update(structural_pairs=len(matrix), structural_accepted=25,
                   structural_rejected=157, provenance_witnesses=len(provenance),
                   graph_projections=len(projections),
                   graph_unique_cases=len({r["case"] for r in projections}),
                   review_candidates=sum(v for k, v in COUNTS.items()
                                         if k.startswith("REVIEW_")),
                   authority="NONE", ack_status="UNKNOWN", physical_replay=False)
    return rows, matrix, provenance, projections, summary


def replay_case(key):
    c = Case.parse(key)
    r = evaluate(c)
    require(r == reference(c), "replay differs")
    return r


def write_evidence(output, commit):
    require(re.fullmatch(r"[0-9a-f]{40}", commit) is not None, "invalid commit")
    rows, matrix, provenance, projections, summary = build()
    output.mkdir()
    data = {"decisions.jsonl": b"".join(canonical(r) for r in rows),
            "structural-matrix.json": canonical(matrix),
            "provenance.json": canonical(provenance),
            "graph-projections.json": canonical(projections)}
    for name, content in data.items():
        with (output / name).open("xb") as stream:
            stream.write(content)
    summary.update(version=VERSION, qualification=QUALIFICATION, commit=commit,
                   hashes={n: sha(b) for n, b in data.items()})
    with (output / "summary.json").open("xb") as stream:
        stream.write(canonical(summary))
    print(json.dumps(summary, sort_keys=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--output", type=Path)
    group.add_argument("--replay")
    args = parser.parse_args()
    if args.replay is not None:
        print(json.dumps(replay_case(args.replay), sort_keys=True))
    else:
        write_evidence(args.output, subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True).strip())


if __name__ == "__main__":
    main()
