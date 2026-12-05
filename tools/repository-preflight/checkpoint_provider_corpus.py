"""Preregistered separate-process provider experiments; synthetic inputs only."""
import argparse
from contextlib import ExitStack
from dataclasses import replace
import json
from pathlib import Path
import re
import subprocess

from checkpoint_provider import Reader, ProviderSession, parse, wire
from checkpoint_provider_process import Host
from intent_framing import encode_history
from intent_model import Binding, InvalidIntent, Kind, Record
from observation_state_space import canonical, require, sha
from recovery_proposal_corpus import FLOOR, LEASE, REVISION, fresh, requested, seeds, setup

VERSION = "checkpoint-provider-v1"
QUALIFICATION = "LIVE_HOST_CHECKPOINT_PROVIDER_ONLY"
# expected issued, validated, reader request attempts
SCENARIOS = {
    "exact": (True, True, 3),
    "older": (False, False, 1),
    "newer": (False, False, 1),
    "foreign-repo": (False, False, 1),
    "wrong-suite": (False, False, 1),
    "below-floor": (False, False, 1),
    "unavailable-issue": (False, False, 1),
    "advance-before": (True, False, 2),
    "unavailable-before": (True, False, 2),
    "advance-final": (True, False, 3),
    "replay": (True, False, 2),
    "restart": (True, False, 2),
    "read-only": (True, True, 3),
    "unavailable-final": (True, False, 3),
    "cas-refused": (True, True, 3),
}


def denied(call):
    try:
        call()
    except InvalidIntent:
        return True
    return False


def histories(c, sample):
    # Independent host fixture history from known intended records,
    # never decode the sample's actual current/ledger bytes.
    records = (Record(Kind.INTENT, sample.binding),)
    if c.ledger == "prepared":
        records += (Record(Kind.PREPARED, sample.binding),)
    other = Binding("ee"*32, "dd"*32, "cc"*32, 236)
    return tuple(encode_history(sample.identity.ledger, r)[0] for r in (
        records[:-1], records, records + (Record(Kind.INTENT, other),)))


def exercise(c, scenario):
    _, sample = setup(c)
    older, current, newer = histories(c, sample)
    scope = requested(c)
    history = older if scenario == "older" else newer if scenario == "newer" else current
    identity = (replace(sample.identity, repository=bytes.fromhex("ef"*32))
                if scenario == "foreign-repo" else sample.identity)
    suite = 3-sample.suite if scenario == "wrong-suite" else sample.suite
    attempts, injected, sources = [], [], []
    issued = validated = False
    errors = []
    with ExitStack() as stack:
        host = stack.enter_context(Host(identity, sample.binding, suite, history))
        sources.append(host)
        if scenario == "unavailable-issue":
            host.stop()
        if scenario == "read-only":
            result = parse(host.read(wire(dict(op="advance", expected=1, history=newer.hex()))))
            require(result == {"error": "read-only"}, "reader changed host state")
        if scenario == "cas-refused":
            require(host.advance(0, newer) == {"advanced": False} and
                    host.advance(1, older) == {"advanced": False}, "invalid host CAS accepted")
        first = None
        def transport(raw):
            nonlocal first
            attempts.append(raw.decode("ascii"))
            n = len(attempts)
            if n == 2 and scenario == "replay":
                injected.append(dict(kind="replay", request=attempts[-1], response=first.decode("ascii")))
                return first
            if n == 2 and scenario == "restart":
                replacement = stack.enter_context(Host(identity, sample.binding, suite, current))
                sources.append(replacement)
                require(replacement.epoch != host.epoch, "host epoch reused")
                host.stop()
                return replacement.read(raw)
            if (n == 2 and scenario == "advance-before") or (n == 3 and scenario == "advance-final"):
                require(host.advance(1, newer) == dict(advanced=True, generation=2,
                            count=len(newer)//192), "valid host CAS refused")
            if (n == 2 and scenario == "unavailable-before") or (n == 3 and scenario == "unavailable-final"):
                host.stop()
            response = host.read(raw)
            if n == 1:
                first = response
            return response
        reader = Reader(transport, identity=sample.identity, binding=sample.binding,
                        suite=sample.suite, epoch=host.epoch, floor=2 if scenario=="below-floor" else 1)
        session = ProviderSession(reader, lease_id=LEASE, revision=REVISION, ordinal_floor=FLOOR)
        token = None
        try:
            token = session.issue(sample, scope)
            issued = True
            require(token.authority == "NONE", "proposal granted authority")
        except InvalidIntent as exc:
            errors.append(str(exc))
        if issued:
            try:
                receipt = session.consume(token, fresh(sample), scope)
                require(receipt.scope is scope and receipt.authority == "NONE" and
                        receipt.ack_status == "UNKNOWN", "receipt granted authority")
                validated = True
            except InvalidIntent as exc:
                errors.append(str(exc))
        replay_denied = denied(lambda: session.consume(token, fresh(sample), scope))
        reissue_denied = denied(lambda: session.issue(sample, scope))
        require(replay_denied and reissue_denied and session.state == "closed",
                "provider session reused")
    require((issued, validated, len(attempts)) == SCENARIOS[scenario], "provider outcome differs")
    require(len(errors) == (0 if validated else 1), "provider error inventory differs")
    row = dict(case=c.key, scenario=scenario, scope=scope.name, issued=issued, validated=validated,
               attempts=len(attempts), replay_denied=replay_denied, reissue_denied=reissue_denied,
               authority="NONE", ack_status="UNKNOWN")
    trace = dict(case=c.key, scenario=scenario, requests=attempts, injected=injected,
                 sources=[h.events for h in sources], errors=errors)
    return row, trace


def build():
    rows, traces = [], []
    for c in seeds():
        for scenario in SCENARIOS:
            row, trace = exercise(c, scenario)
            rows.append(row)
            traces.append(trace)
    summary = dict(cases=len(rows), issued=sum(r["issued"] for r in rows),
                   validated=sum(r["validated"] for r in rows),
                   attempts=sum(r["attempts"] for r in rows),
                   hosts=sum(len(t["sources"]) for t in traces),
                   replay_denied=sum(r["replay_denied"] for r in rows),
                   reissue_denied=sum(r["reissue_denied"] for r in rows),
                   authority="NONE", ack_status="UNKNOWN", durable=False,
                   physical_replay=False)
    require((summary["cases"], summary["issued"], summary["validated"],
             summary["attempts"], summary["hosts"], summary["replay_denied"],
             summary["reissue_denied"]) == (90, 54, 18, 174, 96, 90, 90),
            "provider summary drift")
    return rows, traces, summary


def write_evidence(output, commit):
    require(re.fullmatch(r"[0-9a-f]{40}", commit) is not None, "invalid commit")
    rows, traces, summary = build()
    output.mkdir()
    data = {"cases.jsonl": b"".join(canonical(r) for r in rows),
            "transcripts.jsonl": b"".join(canonical(r) for r in traces)}
    for name, raw in data.items():
        with (output/name).open("xb") as stream:
            stream.write(raw)
    summary.update(version=VERSION, qualification=QUALIFICATION, commit=commit,
                   hashes={n: sha(b) for n,b in data.items()})
    with (output/"summary.json").open("xb") as stream:
        stream.write(canonical(summary))
    print(json.dumps(summary, sort_keys=True))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    write_evidence(args.output, subprocess.check_output(
        ["git", "rev-parse", "HEAD"], text=True).strip())
