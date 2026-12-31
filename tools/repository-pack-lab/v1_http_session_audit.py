"""Independent session, physical connection and pinned answer replay for #145."""

from datetime import datetime
from functools import cache
from hashlib import sha256
import json
from typing import NamedTuple

import v1_first as first
import v1_http_audit as single
import v1_range_oracle as oracle
import v1_ranges as prior
from v1_scale import DLL, REPO, fingerprint, require
from v1_segments import cost

REFERENCE = REPO / "docs/research/results/data/REPO-INDEX-002-20261231-006/results.json"
REFERENCE_PIN = "1ddea4143ed22aee834a9b11112bd58fa59e26e081b6171d92b20a8c35b0b947"
ARENA = 16 << 20
DELAY = 8
MODES = (("direct", 1), ("e2", 1), ("joined", 4), ("joined", 8))
# Save the full wire ledger without repeating object names and JSON field names for every GET.
EVENT = "phase connection name offset bytes range ifMatch status sent fault".split()
ATTEMPT = "slot number offset requested status received outcome".split()


def files():
    return single.files() + ["V1HttpSession.cs", "v1_http_session.py", "v1_http_session_audit.py",
                             "V1-HTTP-SESSION.md"]


@cache
def header():
    require(fingerprint(REFERENCE) == REFERENCE_PIN, "Changed HTTP reference")
    data = json.loads(REFERENCE.read_bytes())
    single.audit(data)
    return data["inputs"]["1"]


class Trial(NamedTuple):
    scenario: str = "adjacent"
    k: int = 2
    mode: str = "joined"
    cap: int = 8
    sockets: str = "pool"
    profile: str = "control"
    fault: str = "none"
    expected: str = "ok"

    @property
    def timed(self):
        return self.profile in ("first", "reverse")


def planned():
    # Keep both TCP policies next to each other. Alternate worker and directory order.
    cells = [(s, k, m, cap) for s in ("dense", "adjacent", "scattered") for k in (2, 4)
             for m, cap in MODES if s != "scattered" or cap != 8]
    cells.extend([("point", 2, "direct", 1), ("point", 2, "joined", 4)])
    for i, (name, k, mode, cap) in enumerate(cells):
        for j in range(2):
            sockets = ("fresh", "pool")[(i + j) % 2]
            yield Trial(name, k, mode, cap, sockets, ("first", "reverse")[(i // 2 + j) % 2])

    yield Trial("scattered", 4, "joined", 4, fault="drop-once")
    for fault in ("drop-once", "drop-before-headers-once"):
        yield Trial(fault=fault)
    for fault in ("drop-always", "drop-before-headers-always"):
        yield Trial(fault=fault, expected="disconnect")
    for fault in ("changed-etag", "drop-then-change", "precondition-open", "wrong-total"):
        yield Trial(fault=fault, expected="rejected")
    yield Trial(fault="drop-then-corrupt", expected="invalid")
    yield Trial(profile="cancel-body", fault="stall", expected="cancelled")
    yield Trial(profile="cancel-backoff", fault="drop-once", expected="cancelled")
    yield Trial(profile="change-catalog", expected="invalid")
    yield Trial(profile="change-section", expected="invalid")
    yield Trial(mode="direct", cap=1, profile="change-catalog", expected="invalid")


@cache
def plan(t):
    if t.mode == "direct":
        spans = prior.forecast(1, t.scenario, 0, "direct")["ranges"]
    else:
        spans = oracle.ranges(1, oracle.touched(1, t.scenario), t.cap << 20, 8 if t.mode == "joined" else 1)
    # Independent prefix sums locate the longest legal wave for each actual byte geometry.
    prefix = [0]
    for r in spans:
        prefix.append(prefix[-1] + r["bytes"])
    waves = []
    start = 0
    while start < len(spans):
        stop = max(i for i in range(start + 1, min(len(spans), start + t.k) + 1)
                   if prefix[i] - prefix[start] <= ARENA)
        waves.append(dict(firstRequest=start, count=stop - start, bytes=prefix[stop] - prefix[start]))
        start = stop
    return spans, waves


def pack(w):
    # Lossless column encoding. Retain each distinct plan once per worker.
    strings = {}
    plans = []
    for e in w["events"]:
        require(set(e) == set(EVENT), "Origin schema")
        for field in ("name", "ifMatch"):
            e[field] = strings.setdefault(e[field], len(strings))
    w["strings"] = list(strings)
    w["events"] = [[e[k] for k in EVENT] for e in w["events"]]
    for s in w["samples"]:
        geometry = [s.pop("ranges"), s.pop("waves")]
        if geometry not in plans:
            plans.append(geometry)
        s["plan"] = plans.index(geometry)
        require(all(set(a) == set(ATTEMPT) for a in s["attempts"]), "Attempt schema")
        s["attempts"] = [[a[k] for k in ATTEMPT] for a in s["attempts"]]
    w["plans"] = plans


def events(w):
    strings = w["strings"]
    for row in w["events"]:
        e = dict(zip(EVENT, row, strict=True))
        for key in ("name", "ifMatch"):
            i = e[key]
            require(type(i) is int and 0 <= i < len(strings), "Bad object dictionary index")
            e[key] = strings[i]
        require(isinstance(e["name"], str) and type(e["range"]) is bool and
                all(type(e[k]) is int and e[k] >= 0 for k in ("phase", "connection", "offset", "bytes", "sent")),
                "Invalid origin event")
        yield e


def expected_hit(t, phase):
    if not phase:
        return False
    if t.timed:
        return (phase in (2, 3, 6)) != (t.profile == "reverse")
    return not t.profile.startswith("change-") if phase == 1 else t.expected == "ok"


def replay(t, phase, hit):
    fault = t.fault if phase == 1 else "none"
    action = t.profile if phase == 1 else "once"
    changed = action.startswith("change-")
    spec = single.Trial(t.scenario, t.k, reader=t.mode, fault=fault, action=action)
    for group in single.groups(spec, *plan(t)):
        if hit and group[0][0] < 0:
            continue
        pairs = []
        for lane, request in enumerate(group):
            for event, attempt in single.replay(spec, request):
                if fault == "precondition-open" and event["fault"] == fault:
                    event["status"] = attempt["status"] = 412
                if changed and (t.mode == "direct" or action == "change-section"):
                    # Serve the same bytes under a deliberately wrong external pin.
                    event["name"] = "0" * 64 + (".gic" if t.mode == "direct" else ".e2")
                pairs.append((event, attempt, lane))
        yield pairs
        if changed:
            break


def check_trace(t, s, phase, seen, lanes, accepted):
    def order(e):
        # Within a wave the lanes may interleave. A retry preserves its end.
        return e["name"], e["offset"] + e["bytes"]

    before = len(accepted)
    attempts = []
    cursor = 0
    for pairs in replay(t, phase, s["directoryHit"]):
        attempts.extend([a[key] for key in ATTEMPT] for _, a, _ in pairs)
        wire = sorted(seen[cursor:cursor + len(pairs)], key=order)
        cursor += len(pairs)
        for (want, a, lane), e in zip(sorted(pairs, key=lambda x: order(x[0])), wire, strict=True):
            require({key: e[key] for key in want} == want and e["phase"] == phase, "Unexpected GET or validator")
            if a["outcome"] == "rejected":
                require(e["sent"] <= e["bytes"] and (e["status"] < 300 or not e["sent"]), "Rejected body")
            else:
                require(e["sent"] == a["received"], "Wire bytes differ")
            conn = e["connection"]
            if lane in lanes:
                require(conn == lanes[lane], "Expected the same physical TCP connection")
            else:
                require(conn > 0 and conn not in accepted, "Replayed or already retired connection")
                accepted.add(conn)
            if t.sockets == "pool" and a["outcome"] == "ok":
                lanes[lane] = conn
            else:
                lanes.pop(lane, None)
        require(max(accepted, default=0) == len(accepted), "Connection accepted outside its wave")
    require(cursor == len(seen) and s["attempts"] == attempts, "Unexpected attempt, ordering or retry")
    require(s["connections"] == len(accepted) - before, "Client/accept count differs")


def check_case(t, w, binary):
    meta = header()
    direct = t.mode == "direct"
    require(w["spec"] == t._asdict() and (w["mode"], w["rangeBytes"], w["parallel"], w["sockets"], w["profile"])
            == (t.mode, t.cap << 20, t.k, t.sockets, t.profile), "Wrong worker or policy")
    require(w["arenaBytes"] == ARENA and w["maxViewBytes"] == first.MIB, "Unmatched memory")
    keys, hits, witness = oracle.workload(1, t.scenario)
    require((w["repositorySha256"], w["catalog"], w["pin"], w["count"], w["keys"]) ==
            (binary, meta["catalog"], "-" if direct else meta["pin"], len(keys) // 32, sha256(keys).hexdigest()),
            "Worker pin or query")
    spans, waves = plan(t)
    width = max(g["count"] for g in waves)
    size = prior.layouts()["real", 1][1][0].size
    log = list(events(w))
    lanes, accepted = {}, set()
    cursor = 0
    phases = 2 if t.profile == "pinned" else 7 if t.timed else 3
    for phase, s in zip(range(phases), w["samples"], strict=True):
        outcome = t.expected if phase == 1 else "ok"
        hit = expected_hit(t, phase)
        changing = phase == 1 and t.profile.startswith("change-")
        require(s["directoryHit"] is hit and s["directoryBytes"] ==
                (0 if hit or changing else meta["directoryBytes"] - 64 * direct), "Directory reuse or bytes")
        require(s["outcome"] == outcome and s["result"] ==
                (dict(hits=hits, digest=witness) if outcome == "ok" else None), "Answer or error")
        require(type(s["plan"]) is int and 0 <= s["plan"] < len(w["plans"]) and
                w["plans"][s["plan"]] == ([[], []] if changing else [spans, waves]), "Range plan")
        require(s["staging"] == (0 if changing else max(b["bytes"] for b in waves)) <= ARENA and
                s["active"] == 0 and s["peak"] == (1 if changing else width) <= t.k, "Staging or concurrency")
        if outcome == "ok":
            verified = (sum(r["count"] for r in spans), sum(r["bytes"] for r in spans),
                        prior.forecast(1, t.scenario, 0, t.mode)["resident"])
        else:
            n = 6 if t.fault == "drop-then-corrupt" else 0
            verified = (n, n * size, 0)
        require((s["opens"], s["verified"], s["resident"]) == verified, "Unexpected image caching or verification")
        count = len(s["attempts"])
        check_trace(t, s, phase, log[cursor:cursor + count], lanes, accepted)
        cursor += count
        cost(s["batch"])
        first.resources(dict(start=s["start"], finish=s["finish"], exitPeak=w["exitPeak"]))
    require(cursor == len(log) and len(accepted) == w["connections"] == w["originConnections"],
            "Unaccounted connection or GET")
    require(w["originActive"] == 0 and width <= w["originPeak"] <= (width if t.timed else t.k),
            "Origin concurrency")
    require(len(w["plans"]) == (2 if t.profile.startswith("change-") else 1), "Unexpected plan records")


def audit(data):
    start = datetime.fromisoformat(data["startedUtc"])
    commit, seq = data["commit"], data["sequence"]
    require(data["dirty"] is False and data["experiment"] == first.EXPERIMENT and data["issues"] == [145]
            and data["referenceSha256"] == REFERENCE_PIN and data["input"] == header()
            and data["columns"] == dict(events=EVENT, attempts=ATTEMPT) and data["delayMs"] == DELAY
            and len(data["affinity"]) == len(set(data["affinity"])) == 4 and min(data["affinity"]) >= 0
            and len(commit) == 40 and len(bytes.fromhex(commit)) == 20 and len(seq) == 3 and seq.isdigit()
            and data["runId"] == f"{first.EXPERIMENT}/RUN-{start:%Y%m%d}-{seq}-{commit[:7]}-linux-x64"
            and datetime.fromisoformat(data["finishedUtc"]) > start, "Run provenance")
    source = data["sourceSha256"]
    binary = data["binariesSha256"][first.ASSEMBLY]
    require(set(source) == set(files()) and all(map(first.is_hash, source.values()))
            and sha256(json.dumps(source, sort_keys=True).encode()).hexdigest() == data["definitionSha256"]
            and first.is_hash(binary) and first.is_hash(data["binariesSha256"][DLL.name]), "Definition or binaries")
    for t, w in zip(planned(), data["cases"], strict=True):
        check_case(t, w, binary)
