"""Independent replay of #145 HTTP requests, transport failures and pinned logical answers."""

from datetime import datetime
from functools import cache
from hashlib import sha256
import json
from typing import NamedTuple

import v1_first as first
import v1_range_oracle as oracle
import v1_ranges as prior
from v1_scale import DLL, REPO, fingerprint, require
from v1_segments import cost

REFERENCE = REPO / "docs/research/results/data/REPO-INDEX-002-20261231-005/results.json"
REFERENCE_PIN = "ef4e1e54af54544cd9506fbecdbfb3ae8e140fe4c1129662521570bef57d14a1"
WAVE_BYTES = 32 << 20
GOALS = (1, 4)


def files():
    return prior.files() + ["V1Http.cs", "V1HttpReader.cs", "V1HttpTransport.cs", "V1-HTTP.md",
                            "v1_http_origin.py", "v1_http.py", "v1_http_audit.py"]


@cache
def inputs():
    require(fingerprint(REFERENCE) == REFERENCE_PIN, "Changed range reference")
    record = json.loads(REFERENCE.read_bytes())
    prior.audit(record)
    return {str(g): record["inputs"][str(g)] for g in GOALS}


class Trial(NamedTuple):
    scenario: str = "adjacent"
    k: int = 1
    delay: int = 0
    goal: int = 1
    round: int = 0
    reader: str = "joined"
    fault: str = "none"
    target: int = 0  # -2 header, -1 GIC, otherwise first section of targeted GET
    action: str = "once"
    expected: str = "ok"


def planned():
    cells = [(s, 4, 8, 1, 3) for s in ("dense", "adjacent", "scattered")]
    cells += [(s, 1, 8, 1, 1) for s in ("dense", "adjacent", "scattered")]
    cells += [("point", 4, 8, 1, 1), ("dense", 4, 0, 1, 1), ("dense", 4, 8, 4, 1)]
    for i, (name, k, delay, g, repeats) in enumerate(cells):
        for r in range(repeats):
            for j in range(3):
                yield Trial(name, k, delay, g, r, prior.MODES[(i + j + r) % 3], action="measure")

    for fault in ("wrong-range", "wrong-total", "wrong-length", "missing-range", "duplicate-range",
                  "wrong-unit", "unknown-total", "missing-length", "duplicate-length", "oversized-headers",
                  "transfer-coded",
                  "ignore-range", "encoded", "multipart", "changed-etag", "weak-etag", "missing-etag",
                  "duplicate-etag", "precondition", "redirect", "forbidden", "drop-then-change"):
        yield Trial(fault=fault, expected="rejected")
    for slot in (-2, -1, 0):
        yield Trial(fault="corrupt", target=slot, expected="invalid")
        yield Trial(fault="drop-once", target=slot)
    yield Trial(fault="wrong-total", target=-2, expected="invalid")
    yield Trial(fault="drop-then-corrupt", expected="invalid")
    yield Trial(reader="e2", fault="corrupt", expected="invalid")
    yield Trial(reader="direct", fault="drop-once")
    yield Trial("scattered", 4, 8, fault="drop-once")
    yield Trial(fault="drop-before-headers-once")
    for fault in ("drop-before-headers-always", "drop-always"):
        yield Trial(fault=fault, expected="disconnect")
    yield Trial("scattered", fault="drop-each-once", expected="disconnect")
    yield Trial(action="cancel-before", expected="cancelled")
    yield Trial(fault="stall", action="cancel-body", expected="cancelled")
    yield Trial(fault="drop-once", action="cancel-backoff", expected="cancelled")
    yield Trial("scattered", 2, fault="stall-peer", expected="rejected")
    yield Trial(fault="stall", action="timeout")


def waves(ranges, k):
    groups = []
    for i, r in enumerate(ranges):
        n = r["bytes"]
        require(0 < n <= prior.MAX_BYTES and 1 <= r["count"] <= prior.MAX_SECTIONS, "Range cap")
        if not groups or groups[-1]["count"] == k or groups[-1]["bytes"] + n > WAVE_BYTES:
            groups.append(dict(firstRequest=i, count=0, bytes=0))
        groups[-1]["count"] += 1
        groups[-1]["bytes"] += n
    return groups


def groups(t, spans, batches):
    """Build the expected request groups with only order inside a group unconstrained."""
    meta = inputs()[str(t.goal)]
    name = meta["pin"] + ".e2"
    gic = meta["directoryBytes"] - 64
    direct = t.reader == "direct"
    if direct:
        yield [(-1, meta["catalog"] + ".gic", 0, gic)]
    else:
        yield [(-2, name, 0, 64)]
        yield [(-1, name, 64, gic)]
    entries = prior.layouts()["real", t.goal][1]
    for wave in batches:
        start = wave["firstRequest"]
        yield [(r["first"], entries[r["first"]].digest.hex() + ".gix" if direct else name,
                r["offset"], r["bytes"]) for r in spans[start:start + wave["count"]]]


def faults(t, slot):
    """Expected effective origin faults for each physical GET in the fixed controls."""
    if t.fault == "drop-each-once" and slot >= 0:
        return ["drop-once", "none"] if slot < 8 else ["drop-once"]
    if t.fault == "stall-peer" and slot >= 0:
        return ["stall" if slot == 0 else "wrong-range"]
    if t.target != slot:
        return ["none"]
    if t.fault in ("drop-always", "drop-before-headers-always"):
        return [t.fault] * 3
    if t.fault in ("drop-then-change", "drop-then-corrupt"):
        return ["drop-once", "changed-etag" if t.fault == "drop-then-change" else "corrupt"]
    if t.action == "timeout" or (t.fault.endswith("-once") and t.action != "cancel-backoff"):
        return [t.fault, "none"]
    return [t.fault]


def replay(t, request):
    slot, name, start, size = request
    is_range = t.reader != "direct"
    pinned = is_range and slot != -2
    for i, fault in enumerate(faults(t, slot), 1):
        status = {"forbidden": 403, "precondition": 412, "redirect": 302,
                  "ignore-range": 200}.get(fault, 206 if is_range else 200)
        if fault.startswith("drop-before-headers"):
            status, received, outcome = 0, 0, "disconnect"
        elif fault in ("drop-once", "drop-always"):
            received, outcome = size // 2, "disconnect"
        elif fault == "stall":
            received, outcome = 32, "timeout" if t.action == "timeout" else "cancelled"
        elif fault in ("none", "corrupt") or (fault == "wrong-total" and slot == -2):
            # The first response establishes the total. The pinned header must independently confirm it.
            received, outcome = size, "ok"
        else:
            received, outcome = 0, "rejected"
        event = dict(name=name, offset=start, bytes=size, range=is_range, ifMatch=f'"{name[:64]}"' if pinned else None,
                     status=status, fault=fault)
        attempt = dict(slot=slot, number=i, offset=start, requested=size, received=received, outcome=outcome,
                       status=0 if fault == "oversized-headers" else status)
        yield event, attempt
        if status:
            pinned = True
        if is_range:
            start += received
            size -= received


def check_wire(w, t, spans, batches):
    events = w["events"]
    attempts = []
    offset = 0

    def order(e):
        require(isinstance(e["name"], str) and type(e["offset"]) is type(e["bytes"]) is int and
                type(e["range"]) is bool, "Invalid GET coordinates")
        # A retry keeps the original end. A stable sort by that end permits
        # independent transfers to interleave but preserves each retry chain.
        return e["name"], e["offset"] + e["bytes"]

    if t.action != "cancel-before":
        # Warmup and the timed pass use separate clients and the same sequence of GETs.
        for _ in range(2 if t.action == "measure" else 1):
            attempts = []
            for group in groups(t, spans, batches):
                pairs = [p for req in group for p in replay(t, req)]
                attempts.extend(a for _, a in pairs)
                expected = sorted(pairs, key=lambda p: order(p[0]))
                actual = sorted(events[offset:offset + len(pairs)], key=order)
                for (event, attempt), seen in zip(expected, actual, strict=True):
                    require({k: seen[k] for k in event} == event, "Origin GET, validator, fault or status")
                    # An early reject can close the socket at any point in the origin write.
                    if attempt["outcome"] == "rejected":
                        cap = inputs()[str(t.goal)]["bytes"] if event["fault"] == "ignore-range" else event["bytes"]
                        require(0 <= seen["sent"] <= cap and (seen["status"] <= 299 or seen["sent"] == 0),
                                "Rejected transfer size")
                    else:
                        require(seen["sent"] == attempt["received"], "Origin/client body disagreement")
                offset += len(pairs)
                if t.expected != "ok" and group[0][0] >= (8 if t.fault == "drop-each-once" else t.target):
                    break
    require(offset == len(events) and attempts == w["attempts"], "Missing or unexpected request or retry")
    peak = max((x["count"] for x in batches), default=int(bool(attempts)))
    require(w["active"] == w["originActive"] == 0 and w["peak"] == peak <= t.k and
            int(bool(attempts)) <= w["originPeak"] <= peak, "In-flight requests")
    if (t.delay or t.fault == "stall-peer") and peak > 1:
        require(w["originPeak"] == peak, "Did not exercise planned concurrency")


def check_case(t, w, binary):
    meta = inputs()[str(t.goal)]
    direct = t.reader == "direct"
    keys, hits, witness = oracle.workload(t.goal, t.scenario)
    require(w["spec"] == t._asdict() and (w["mode"], w["parallel"], w["probe"]) == (t.reader, t.k, t.action)
            and w["attemptMs"] == (350 if t.action == "timeout" else 3000), "Worker order or policy")
    require((w["repositorySha256"], w["catalog"], w["pin"], w["count"], w["keys"]) ==
            (binary, meta["catalog"], "-" if direct else meta["pin"], len(keys) // 32, sha256(keys).hexdigest()),
            "Worker pin or query")
    require(w["warm"] == (witness if t.action == "measure" else None) and w["outcome"] == t.expected and
            w["result"] == (dict(hits=hits, digest=witness) if t.expected == "ok" else None), "Answer or error")
    forecast = prior.forecast(t.goal, t.scenario, 0, t.reader)
    planned_body = t.action != "cancel-before" and (t.expected == "ok" or t.target >= 0)
    spans = forecast["ranges"] if planned_body else []
    batches = waves(spans, t.k)
    directory = (meta["directoryBytes"] - 64 * direct) if planned_body else 0
    require((w["directoryBytes"], w["ranges"], w["waves"]) == (directory, spans, batches), "Request plan")
    require(w["staging"] == max((b["bytes"] for b in batches), default=0) <= WAVE_BYTES, "Arena limit")
    if t.expected == "ok":
        require((w["opens"], w["verified"], w["resident"]) ==
                (forecast["opens"], forecast["bytes"], forecast["resident"]), "Verified image accounting")
    else:
        # The joined corruption lands at the start of child 4, or child 6 on suffix recovery.
        verified = 0
        if t.fault == "drop-each-once" or (t.reader == "joined" and t.target == 0 and t.fault == "corrupt"):
            verified = 4
        if t.fault == "drop-then-corrupt":
            verified = 6
        size = prior.layouts()["real", 1][1][0].size
        require((w["opens"], w["verified"], w["resident"]) ==
                (verified, verified * size, size if t.fault == "drop-each-once" else 0), "Discarded prefix")
    check_wire(w, t, spans, batches)
    cost(w["batch"])
    first.resources(w)


def audit(data):
    start = datetime.fromisoformat(data["startedUtc"])
    commit, seq = data["commit"], data["sequence"]
    require(data["dirty"] is False and data["experiment"] == first.EXPERIMENT and data["issues"] == [145]
            and data["referenceSha256"] == REFERENCE_PIN and data["inputs"] == inputs()
            and len(set(data["affinity"])) == 4 and min(data["affinity"]) >= 0
            and len(commit) == 40 and len(bytes.fromhex(commit)) == 20 and len(seq) == 3 and seq.isdigit()
            and data["runId"] == f"{first.EXPERIMENT}/RUN-{start:%Y%m%d}-{seq}-{commit[:7]}-linux-x64"
            and datetime.fromisoformat(data["finishedUtc"]) > start, "Run provenance")
    source = data["sourceSha256"]
    binary = data["binariesSha256"][first.ASSEMBLY]
    require(set(source) == set(files()) and all(map(first.is_hash, source.values()))
            and sha256(json.dumps(source, sort_keys=True).encode()).hexdigest() == data["definitionSha256"]
            and first.is_hash(binary) and first.is_hash(data["binariesSha256"][DLL.name]), "Definition or binaries")
    for spec, w in zip(planned(), data["cases"], strict=True):
        check_case(spec, w, binary)
