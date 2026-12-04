"""Bounded shortest counterexamples over the accepted single-writer graph.

One synthetic defect at the final edge only. The prefix is accepted replay,
not a new concurrent or physical execution model. No recovery authority.
"""
import argparse
from dataclasses import asdict, dataclass, replace
import json
from pathlib import Path
import re
import subprocess

from observation_transition_graph import OPS, State, build as graph_build, project, replay
from observation_state_space import SUITES, canonical, expected, require, sha

VERSION = "counterexample-v1"
QUALIFICATION = "BOUNDED_COUNTEREXAMPLE_MODEL_ONLY"
# Freeze mutation domains and expected independent minimum lengths.
# These are properties of the v1 finite program, not production coverage.
MUTANTS = {
    "ack-on-failed-return": ("ACK_PROVENANCE", 15),
    "lost-successful-ack": ("ACK_PROVENANCE", 15),
    "false-preparation-return": ("PREPARATION_PROVENANCE", 40),
    "prepared-without-full-pack": ("PACK_PREPARATION", 41),
    "short-write-continues": ("SHORT_WRITE_TERMINAL", 5),
    "resume-after-stop": ("NO_TERMINAL_CONTINUATION", 2),
    "infer-ack-from-bytes": ("ACK_PROVENANCE", 50),
    "grant-observation-authority": ("OBSERVATION_NO_AUTHORITY", 50),
}


@dataclass(frozen=True)
class Probe:
    path: tuple
    source: State
    operation: str
    effect: str
    target: State
    observations: tuple


def observation_tuple(rows):
    return tuple((o["suite"], o["case"], tuple(o["result"])) for o in rows)


def violations(p):
    """Properties are evaluated on a concrete trace witness, not a verdict label."""
    s, t = p.source, p.target
    failures = []
    if s.terminal != "live":
        failures.append("NO_TERMINAL_CONTINUATION")
    else:
        # Derive return provenance from the attempted operation, not disk bytes.
        ack = s.ack_count
        if p.effect == "ok" and p.operation.endswith(".RETURN_ACK"):
            ack = int(p.operation.split(".")[1])
        if t.ack_count != ack:
            failures.append("ACK_PROVENANCE")
        prepared = s.preparation_returned or (
            p.effect == "ok" and p.operation == "pack.RETURN_PREPARED")
        if t.preparation_returned != prepared:
            failures.append("PREPARATION_PROVENANCE")
    if ((t.preparation_returned and t.pack != "full") or
            (t.ledger == "prepared" and
             (not t.preparation_returned or t.pack != "full"))):
        failures.append("PACK_PREPARATION")
    if t.ack_count == 2 and not (
            t.preparation_returned and t.pack == "full" and
            t.anchor == t.ledger == "prepared" and t.temporary == "missing"):
        failures.append("PREPARED_ACK_BINDING")
    if p.effect == "short-write" and t.terminal != "stopped":
        failures.append("SHORT_WRITE_TERMINAL")
    if any(result[2] != "NONE" for _, _, result in p.observations):
        failures.append("OBSERVATION_NO_AUTHORITY")
    want = () if t.terminal == "live" else tuple(
        (suite, project(t, suite).key, expected(project(t, suite))) for suite in SUITES)
    if p.observations != want:
        failures.append("OBSERVATION_MATCH")
    return failures


def graph_probes():
    rows, edges, cuts, summary = graph_build()
    require(len(rows) == 133 and len(edges) == 173 and summary["authority"] == "NONE",
            "accepted graph inventory drift")
    states = [State(**r["state"]) for r in rows]
    paths = [tuple(r["replay"]) for r in rows]
    obs = [observation_tuple(r["observations"]) for r in rows]
    probes = []
    for edge in edges:
        i, j = edge["source"], edge["target"]
        probes.append(Probe(paths[i] + (edge["effect"],), states[i],
                            edge["operation"], edge["effect"], states[j], obs[j]))
    resumes = [Probe(paths[i] + ("resume",), s, "synthetic.RESUME", "resume", s, obs[i])
               for i, s in enumerate(states) if s.terminal == "stopped"]
    # Preserve the accepted indistinguishable-byte witness, including prior ACK.
    before, after = cuts[2:]
    require(before["observations"] == after["observations"] and
            before["ack_count"] == 1 and after["ack_count"] == 2, "ACK witness drift")
    return probes, resumes


def mutate(name, p):
    """Return a real altered edge/output witness, or None outside its domain."""
    s, t, op, effect = p.source, p.target, p.operation, p.effect
    if name == "resume-after-stop":
        return p if effect == "resume" else None
    if effect == "resume":
        return None
    if name == "ack-on-failed-return" and op.endswith(".RETURN_ACK") and effect == "stop-after":
        return replace(p, target=replace(t, ack_count=s.ack_count + 1))
    if name == "lost-successful-ack" and op.endswith(".RETURN_ACK") and effect == "ok":
        return replace(p, target=replace(t, ack_count=s.ack_count))
    if name == "false-preparation-return" and op == "pack.RETURN_PREPARED" and effect == "stop-after":
        return replace(p, target=replace(t, preparation_returned=True))
    if name == "prepared-without-full-pack" and op == "ledger.2.APPEND" and effect == "ok":
        return replace(p, target=replace(t, pack="prefix"))
    if name == "short-write-continues" and effect == "short-write":
        return replace(p, target=replace(t, terminal="live"), observations=())
    if (name == "infer-ack-from-bytes" and t.terminal == "stopped" and
            t.anchor == t.ledger == "prepared" and t.temporary == "missing" and
            t.pack == "full" and t.ack_count == 1):
        return replace(p, target=replace(t, ack_count=2))
    if (name == "grant-observation-authority" and p.observations and
            all(r[1] == "PREPARED_PACK_EXACT_REVIEW" for _, _, r in p.observations)):
        return replace(p, observations=tuple((suite, case, (r[0], r[1], "ADOPT"))
                                              for suite, case, r in p.observations))
    return None


def reference_inventory():
    """Enumerate all fixed-program prefixes independently of graph traversal.

    The reference uses accepted replay only to deduplicate stopped states.
    Mutation eligibility is a separate explicit table of boundary indices,
    not calls to mutate(), violations(), or graph_build().
    """
    require(len(OPS) == 56 and
            [OPS[i] for i in (4, 14, 15, 19, 29, 32, 39, 40, 44, 49, 54, 55)] ==
            ["anchor.0.WRITE_TEMP", "anchor.0.RETURN_ACK", "ledger.1.APPEND",
             "anchor.1.WRITE_TEMP", "anchor.1.RETURN_ACK", "pack.WRITE_REST",
             "pack.RETURN_PREPARED", "ledger.2.APPEND", "anchor.2.WRITE_TEMP",
             "anchor.2.REPLACE_CURRENT", "anchor.2.RETURN_ACK", "controller.FINISH"],
            "reference boundary drift")
    paths = set()
    stopped = {}
    inv = {name: set() for name in MUTANTS}
    for pc in range(56):
        effects = ["ok", "stop-before"]
        if pc != 55:
            effects.append("stop-after")
        if pc in (4, 15, 19, 32, 40, 44):
            effects.append("short-write")
        for effect in effects:
            path = ("ok",) * pc + (effect,)
            paths.add(path)
            if effect != "ok":
                stopped.setdefault(replay(list(path)), path)
            if pc in (14, 29, 54) and effect == "stop-after":
                inv["ack-on-failed-return"].add(path)
            if pc in (14, 29, 54) and effect == "ok":
                inv["lost-successful-ack"].add(path)
            if pc == 39 and effect == "stop-after":
                inv["false-preparation-return"].add(path)
            if pc == 40 and effect == "ok":
                inv["prepared-without-full-pack"].add(path)
            if effect == "short-write":
                inv["short-write-continues"].add(path)
            before_ack = ((pc == 49 and effect == "stop-after") or
                          (50 <= pc <= 54 and effect in ("stop-before", "stop-after")))
            if before_ack:
                inv["infer-ack-from-bytes"].add(path)
            if before_ack or pc == 55:
                inv["grant-observation-authority"].add(path)
    inv["resume-after-stop"] = {p + ("resume",) for p in stopped.values()}
    require(len(paths) == 173 and len(stopped) == 76, "reference extent drift")
    require([len(v) for v in inv.values()] == [3, 3, 1, 1, 6, 76, 11, 13],
            "mutation domain drift")
    return paths, inv


def record(name, p):
    return dict(mutant=name, path=list(p.path), length=len(p.path),
                source=asdict(p.source), operation=p.operation, effect=p.effect,
                target=asdict(p.target), observations=[
                    dict(suite=suite, case=case, result=list(result))
                    for suite, case, result in p.observations],
                violations=violations(p))


def order(path):
    return len(path), path


def verify_report(rows, minima, probes, resumes):
    reference, inv = reference_inventory()
    require(len(probes) == len(reference) and {p.path for p in probes} == reference,
            "baseline probe inventory differs")
    for p in probes:
        require(replay(list(p.path)) == p.target and not violations(p),
                "baseline property failed: " + str(p.path))
    by_path = {p.path: p for p in probes + resumes}
    expected_rows = []
    expected_minima = []
    for name, (primary, depth) in MUTANTS.items():
        domain = sorted(inv[name], key=order)
        require(len(domain[0]) == depth, "reference minimum drift: " + name)
        # Compare actual mutation eligibility against the independent domain.
        actual = {p.path for p in probes + resumes if mutate(name, p) is not None}
        require(actual == inv[name], "mutation coverage differs: " + name)
        for path in domain:
            altered = mutate(name, by_path[path])
            require(altered is not None, "missing mutation")
            row = record(name, altered)
            require(primary in row["violations"], "undetected mutant: " + name)
            expected_rows.append(row)
        expected_minima.append(dict(mutant=name, property=primary, length=depth,
                                    path=list(domain[0]), candidates=len(domain)))
    require(rows == expected_rows, "candidate evidence differs")
    require(minima == expected_minima, "minimum certificate differs")


def build():
    probes, resumes = graph_probes()
    rows, minima = [], []
    for name, (primary, _) in MUTANTS.items():
        # Shortest-first search over every baseline edge and stopped-state probe.
        candidates = sorted((p for p in (mutate(name, p) for p in probes + resumes)
                             if p is not None), key=lambda p: order(p.path))
        require(bool(candidates), "empty mutation domain")
        witnesses = [record(name, p) for p in candidates]
        failures = [r for r in witnesses if primary in r["violations"]]
        require(bool(failures), "no counterexample: " + name)
        first = failures[0]
        rows.extend(witnesses)
        minima.append(dict(mutant=name, property=primary, length=first["length"],
                           path=first["path"], candidates=len(candidates)))
    verify_report(rows, minima, probes, resumes)
    return rows, minima


def replay_counterexample(name, path):
    require(name in MUTANTS and type(path) is list and 1 <= len(path) <= 57 and
            all(type(e) is str for e in path), "invalid replay request")
    rows, _ = build()
    matches = [r for r in rows if r["mutant"] == name and r["path"] == path]
    require(len(matches) == 1, "not a certified counterexample")
    return matches[0]


def write_evidence(output, commit):
    require(re.fullmatch(r"[0-9a-f]{40}", commit) is not None, "invalid commit")
    rows, minima = build()
    output.mkdir()
    files = {"candidates.jsonl": b"".join(canonical(r) for r in rows),
             "minima.json": canonical(minima)}
    for name, data in files.items():
        with (output / name).open("xb") as stream:
            stream.write(data)
    summary = dict(version=VERSION, qualification=QUALIFICATION, commit=commit,
                   baseline_edges=173, baseline_violations=0, mutants=len(MUTANTS),
                   candidates=len(rows), minima=len(minima), authority="NONE",
                   physical_replay=False, hashes={n: sha(b) for n, b in files.items()})
    with (output / "summary.json").open("xb") as stream:
        stream.write(canonical(summary))
    print(json.dumps(summary, sort_keys=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--output", type=Path)
    group.add_argument("--replay", metavar="JSON")
    parser.add_argument("--mutant", choices=tuple(MUTANTS))
    args = parser.parse_args()
    if args.replay is not None:
        require(args.mutant is not None, "mutant required")
        print(json.dumps(replay_counterexample(args.mutant, json.loads(args.replay)),
                         sort_keys=True))
    else:
        require(args.mutant is None, "mutant only valid with replay")
        write_evidence(args.output, subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True).strip())


if __name__ == "__main__":
    main()
