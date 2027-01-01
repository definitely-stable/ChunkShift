"""#145 mixed-locality BatchLocate with a shared HTTP payload rate and matched local inputs."""

import argparse
from collections import defaultdict, deque
from datetime import datetime, timezone
from functools import cache
from hashlib import sha256
import json
import os
from pathlib import Path
from statistics import median
from threading import Lock
from time import monotonic_ns
from typing import NamedTuple

import v1_first as first
import v1_http as previous
from v1_http_origin import Origin
import v1_http_session_audit as review
import v1_range_oracle as oracle
import v1_ranges as prior
from v1_scale import BIN, DLL, REPO, fingerprint, metadata, require
from v1_sections import BUDGET
from v1_segments import cost

REFERENCE = REPO / "docs/research/results/data/REPO-INDEX-002-20261231-007/results.json"
REFERENCE_PIN = "08c76a00dd548285cc32cf3a7571e555c8c30c0b949cac0523ae8cf5a1c4dc69"
RATE = 100 << 20
BLOCK = 64 << 10
NS = 10**9
COLUMNS = dict(events=review.EVENT, attempts=review.ATTEMPT, charges=["connection", "arrivalDeltaNs", "waitNs"])
QUERIES = ("dense", *oracle.MIXED)
# (K, cap in MiB). A takes one whole child per GET. Local execution is sequential.
HTTP = ((2, 1), (2, 8), (4, 1), (4, 4))
LOCAL = ((0, 1), (0, 8), (0, 4))


class SharedLink:
    """Reserve non-overlapping transmission slots for the origin, across all TCP handlers."""

    def __init__(self):
        self._lock = Lock()
        self._last = self._due = 0
        self.charges = [[], []]  # warmup and timed call, flattened triples in reservation order

    def __call__(self, event, size, stopping):
        require(0 < size <= BLOCK, "Unexpected body block")
        log = self.charges[event["phase"]]
        with self._lock:
            now = monotonic_ns()
            due = self._due = max(self._due, now) + (size * NS + RATE - 1) // RATE
            log.extend((event["connection"], now - self._last if log else 0, None))
            self._last = now
            index = len(log) - 1
        # Do not keep the lock while waiting. A slow lane must still pay for
        # every byte, and can never have two outstanding reservations.
        while (released := monotonic_ns()) < due:
            if stopping.wait((due - released) / NS):
                raise ConnectionAbortedError("Origin stopping")
        log[index] = released - now


def replay(charges, events, elapsed_ms):
    """Infer exact block sizes per connection from the independently checked wire trace."""
    queues = defaultdict(deque)
    for e in events:
        n = e["sent"]
        queues[e["connection"]].extend(min(n - i, BLOCK) for i in range(0, n, BLOCK))
    require(charges and len(charges) == 3 * sum(map(len, queues.values())) and charges[1] == 0,
            "Incomplete bandwidth ledger")
    arrival = due = 0
    released = {}
    it = iter(charges)
    for lane, delta, wait in zip(it, it, it, strict=True):
        require(all(type(x) is int and x >= 0 for x in (lane, delta, wait)) and queues.get(lane),
                "Unknown or exhausted lane")
        arrival += delta
        require(arrival >= released.get(lane, 0), "More than one reservation on a lane")
        n = queues[lane].popleft()
        due = max(due, arrival) + 1 + (n * NS - 1) // RATE
        released[lane] = arrival + wait
        require(released[lane] >= due, "Early grant or per-connection bandwidth")
    require(max(released.values()) <= elapsed_ms * 10**6, "Grant outside measured interval")


class Case(NamedTuple):
    round: int
    scenario: str
    k: int
    cap: int

    @property
    def trial(self):
        return review.Trial(self.scenario, self.k, "direct" if self.cap == 1 else "joined",
                            self.cap, profile="pinned")


def planned():
    # Balanced Latin square for HTTP. Every directed pair occurs once per
    # workload within a row. Three cyclic orders for the three local modes.
    for arms, steps in ((HTTP, (0, 1, 3, 2)), (LOCAL, (0, 1, 2))):
        for r in range(len(arms)):
            for offset in range(len(QUERIES)):
                i = (r + offset) % len(QUERIES)
                # Run each HTTP row and its reverse together. This also alternates
                # which of the two E2 policies goes first in every workload.
                shift = (0, 2, 1, 3)[r] + 2 * i if arms == HTTP else r + i
                for j in steps:
                    yield Case(r, QUERIES[i], *arms[(shift + j) % len(arms)])


def files():
    return review.files() + ["v1_bandwidth.py", "V1-BANDWIDTH.md",
                             "../../src/ChunkShift.Repository/Indexes/Experimental/SectionLifecycle.cs"]


@cache
def header():
    require(fingerprint(REFERENCE) == REFERENCE_PIN, "Changed session reference")
    data = json.loads(REFERENCE.read_bytes())
    review.audit(data)
    return data["input"]


def execute(case, objects, query):
    meta, t = header(), case.trial
    pin = "-" if t.mode == "direct" else meta["pin"]
    if not case.k:
        source = objects[meta["catalog"] + ".gic" if pin == "-" else pin + ".e2"].parent
        w = first.worker(DLL, "index-ranges", source, meta["catalog"], t.mode, pin, str(t.cap << 20), "8", "0", query)
    else:
        link = SharedLink()
        with Origin(objects, review.DELAY, pace=link) as origin:
            w = first.worker(DLL, "index-http-session", origin.url, meta["catalog"], t.mode, pin,
                             str(t.k), str(t.cap), t.sockets, t.profile, query)
            require(origin.wait_idle(), "Origin still active")
            w.update(spec=t._asdict(), events=origin.events, originConnections=origin.connections,
                     originPeak=origin.peak, originActive=origin.active, charges=link.charges)
        review.pack(w)
    w["case"] = case._asdict()
    return w


def check_case(case, w, binary):
    require(w["case"] == case._asdict(), "Unexpected case or worker order")
    t, meta = case.trial, header()
    if case.k:
        review.check_case(t, w, binary)
        require(w["originPeak"] == t.k and w["connections"] == t.k, "Wrong effective width")
        for i, (charges, s) in enumerate(zip(w["charges"], w["samples"], strict=True)):
            replay(charges, (e for e in review.events(w) if e["phase"] == i), s["batch"]["ms"])
        return

    direct = t.mode == "direct"
    expected = prior.forecast(1, t.scenario, 0, t.mode)
    if not direct:
        expected["ranges"] = oracle.ranges(1, oracle.touched(1, t.scenario), t.cap << 20, 8)
    require((w["repositorySha256"], w["catalog"], w["mode"], w["pin"], w["directoryBytes"]) ==
            (binary, meta["catalog"], t.mode, "-" if direct else meta["pin"], meta["directoryBytes"] - 64 * direct),
            "Wrong local objects")
    maximum = max(e.size for e in prior.layouts()["real", 1][1])
    require((w["cache"], w["budget"], w["maximum"], w["maxBytes"], w["maxSections"]) ==
            (False, BUDGET, maximum, t.cap << 20, 8), "Local policy")
    keys, hits, witness = oracle.workload(1, t.scenario)
    s, = w["samples"]
    require((s["keys"], s["count"], s["hits"], s["digest"]) ==
            (sha256(keys).hexdigest(), 1000, hits, witness), "Changed local answer or query")
    require({k: s[k] for k in expected} == expected and s["resident"] <= maximum, "Local image replay")
    cost(w["open"])
    cost(s["batch"])
    first.resources(dict(start=s["start"], finish=s["finish"], exitPeak=w["exitPeak"]))


def run(root, images, sections, cpus, sequence):
    require(not root.is_relative_to(REPO) and len(cpus) == len(set(cpus)) == 4 and
            set(cpus) <= os.sched_getaffinity(0), "Use external output and four distinct permitted CPUs")
    root.mkdir(exist_ok=False, parents=True)
    os.sched_setaffinity(0, cpus)
    data = metadata(first.EXPERIMENT, sequence, [145], files())
    require(not data["dirty"] and all(data["commit"].encode() in path.read_bytes()
                                      for path in (DLL, BIN / first.ASSEMBLY)), "Use a clean Release build")
    data.update(sequence=sequence, affinity=sorted(cpus), referenceSha256=REFERENCE_PIN, input=header(),
                delayMs=review.DELAY, bytesPerSecond=RATE, blockBytes=BLOCK, columns=COLUMNS, cases=[])
    objects = previous.prepare(images, sections, 1)
    for scenario in QUERIES:
        (root / f"{scenario}.keys").write_bytes(oracle.workload(1, scenario)[0])
    for case in planned():
        w = execute(case, objects, root / f"{case.scenario}.keys")
        try:
            check_case(case, w, data["binariesSha256"][first.ASSEMBLY])
        except Exception:
            (root / "failed.json").write_text(json.dumps(w))
            raise
        data["cases"].append(w)
        if len(data["cases"]) % 12 == 0:
            print("verified workers", len(data["cases"]), flush=True)
    data["finishedUtc"] = datetime.now(timezone.utc).isoformat()
    (root / "results.json").write_text(json.dumps(data, separators=(",", ":")) + "\n")
    return data


def audit(data):
    start = datetime.fromisoformat(data["startedUtc"])
    commit, seq = data["commit"], data["sequence"]
    require(data["dirty"] is False and data["experiment"] == first.EXPERIMENT and data["issues"] == [145]
            and data["referenceSha256"] == REFERENCE_PIN and data["input"] == header()
            and data["columns"] == COLUMNS and data["delayMs"] == review.DELAY
            and data["bytesPerSecond"] == RATE and data["blockBytes"] == BLOCK
            and len(data["affinity"]) == len(set(data["affinity"])) == 4 and min(data["affinity"]) >= 0
            and len(commit) == 40 and len(bytes.fromhex(commit)) == 20 and len(seq) == 3 and seq.isdigit()
            and data["runId"] == f"{first.EXPERIMENT}/RUN-{start:%Y%m%d}-{seq}-{commit[:7]}-linux-x64"
            and datetime.fromisoformat(data["finishedUtc"]) > start, "Run provenance or link settings")
    source = data["sourceSha256"]
    binary = data["binariesSha256"][first.ASSEMBLY]
    require(set(source) == set(files()) and all(map(first.is_hash, source.values()))
            and sha256(json.dumps(source, sort_keys=True).encode()).hexdigest() == data["definitionSha256"]
            and first.is_hash(binary) and first.is_hash(data["binariesSha256"][DLL.name]), "Definition or binaries")
    for case, w in zip(planned(), data["cases"], strict=True):
        check_case(case, w, binary)


def screen(a, b, ratio):
    return median(a) <= ratio * median(b) and sum(x < y for x, y in zip(a, b, strict=True)) >= 3


def report(data):
    print(data["runId"], len(data["cases"]), "verified workers")
    for scenario in QUERIES:
        times = {}
        for k, cap in (*HTTP, *LOCAL):
            cells = [w for w in data["cases"] if (w["case"]["scenario"], w["case"]["k"], w["case"]["cap"])
                     == (scenario, k, cap)]
            samples = [w["samples"][-1] for w in cells]
            times[k, cap] = values = [s["batch"]["ms"] for s in samples]
            count = len(samples[0]["attempts" if k else "ranges"])
            speed = round(samples[0]["verified"] / first.MIB * 1000 / median(values), 2) if k else None
            wins = sum(a < b for a, b in zip(values, times[k, 1], strict=True))
            print(scenario, f"K={k} MiB={cap}", "requests", count, "ms (min,median,max)",
                  [round(x, 2) for x in (min(values), median(values), max(values))],
                  "HTTP MiB/s", speed, "paired wins vs A", wins if cap > 1 else "-")
        a, b = times[2, 8], times[4, 4]
        print("E2 2x8 paired wins vs 4x4", sum(x < y for x, y in zip(a, b, strict=True)))
        print("Screen vs same-K A (2x8, 4x4)", screen(a, times[2, 1], 0.9), screen(b, times[4, 1], 0.9),
              "E2 head-to-head (2x8, 4x4)", screen(a, b, 0.95), screen(b, a, 0.95))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--audit", action="store_true")
    parser.add_argument("--images", type=Path)
    parser.add_argument("--sections", type=Path)
    parser.add_argument("--cpus", nargs=4, type=int)
    parser.add_argument("--sequence", default="008")
    args = parser.parse_args()
    if args.audit:
        data = json.loads((args.root / "results.json").read_bytes())
    else:
        require(args.images and args.sections and args.cpus and len(args.sequence) == 3 and args.sequence.isdigit(),
                "Specify --images, --sections, --cpus and three-digit sequence")
        data = run(args.root.resolve(), args.images.resolve(), args.sections.resolve(), args.cpus, args.sequence)
    audit(data)
    report(data)
