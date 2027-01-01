"""#145 matched-memory HTTP connection and verified directory reuse."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from statistics import median

import v1_first as first
import v1_http as previous
from v1_http_origin import Origin
import v1_http_session_audit as review
from v1_scale import BIN, DLL, REPO, metadata, require


def execute(t, objects, query):
    header = review.header()
    name = header["pin"] + ".e2"
    served = dict(objects)
    if t.profile == "change-section":
        served["0" * 64 + ".e2"] = served[name]
    if t.profile == "change-catalog" and t.mode == "direct":
        served["0" * 64 + ".gic"] = served[header["catalog"] + ".gic"]
    target = (name, header["directoryBytes"]) if t.fault != "none" else None
    pin = "-" if t.mode == "direct" else header["pin"]
    with Origin(served, review.DELAY, t.fault, target, target_phase=1) as origin:
        w = first.worker(DLL, "index-http-session", origin.url, header["catalog"], t.mode, pin,
                         str(t.k), str(t.cap), t.sockets, t.profile, query)
        require(origin.wait_idle(), "Origin still active after session")
        w.update(spec=t._asdict(), events=origin.events, originConnections=origin.connections,
                 originPeak=origin.peak, originActive=origin.active)
    review.pack(w)
    return w


def run(root, images, sections, cpus, sequence):
    require(not root.is_relative_to(REPO) and len(cpus) == len(set(cpus)) == 4 and
            set(cpus) <= os.sched_getaffinity(0), "Expected external directory and four distinct allowed CPUs")
    root.mkdir(exist_ok=False, parents=True)
    os.sched_setaffinity(0, cpus)
    data = metadata(first.EXPERIMENT, sequence, [145], review.files())
    require(not data["dirty"] and all(data["commit"].encode() in path.read_bytes()
                                      for path in (DLL, BIN / first.ASSEMBLY)), "Use a clean Release build of this revision")
    data.update(sequence=sequence, affinity=sorted(os.sched_getaffinity(0)), referenceSha256=review.REFERENCE_PIN,
                input=review.header(), delayMs=review.DELAY, columns=dict(events=review.EVENT, attempts=review.ATTEMPT),
                cases=[])
    objects = previous.prepare(images, sections, 1)
    for t in review.planned():
        path = root / (t.scenario + ".keys")
        if not path.exists():
            path.write_bytes(review.oracle.workload(1, t.scenario)[0])
        sample = execute(t, objects, path)
        try:
            review.check_case(t, sample, data["binariesSha256"][first.ASSEMBLY])
        except Exception:
            (root / "failed.json").write_text(json.dumps(sample, indent=2))
            raise
        data["cases"].append(sample)
        if len(data["cases"]) % 8 == 0:
            print("verified sessions", len(data["cases"]), flush=True)
    data["finishedUtc"] = datetime.now(timezone.utc).isoformat()
    (root / "results.json").write_text(json.dumps(data, separators=(",", ":")) + "\n")
    return data


def summary(w, hit):
    samples = [s for s in w["samples"][1:] if s["directoryHit"] == hit]
    require(len(samples) == 3, "Expected three timed calls")
    s = samples[0]
    return dict(gets=len(s["attempts"]), peak=s["peak"], waves=len(w["plans"][s["plan"]][1]),
                connections=s["connections"], bytes=s["directoryBytes"] + s["verified"], staging=s["staging"],
                rss=max(first.peak(dict(start=x["start"], finish=x["finish"], exitPeak=w["exitPeak"])) for x in samples),
                **{k: median(x["batch"][k] for x in samples) for k in ("ms", "cpuMs", "allocated")},
                **{k: median(x["finish"][k] - x["start"][k] for x in samples) for k in ("minor", "major")})


def report(data):
    print(data["runId"], len(data["cases"]), "verified sessions")
    arms = {(t.scenario, t.k, t.mode, t.cap, t.sockets, hit): summary(w, hit)
            for t, w in zip(review.planned(), data["cases"], strict=True) if t.timed for hit in (False, True)}
    print("Medians in ms for fresh/open, fresh/pinned, pool/open and pool/pinned")
    for cell in dict.fromkeys(k[:4] for k in arms):
        a = [arms[*cell, sockets, hit] for sockets in ("fresh", "pool") for hit in (False, True)]
        print(*cell, [round(x["ms"], 2) for x in a], "open/pinned GETs", a[0]["gets"], a[1]["gets"])
    for k in (2, 4):
        a = arms["dense", k, "direct", 1, "pool", True]
        b = arms["dense", k, "joined", 4, "pool", True]
        print("Dense joined 4 MiB screen", k, b["bytes"] == a["bytes"] and b["gets"] <= a["gets"] / 2
              and b["ms"] <= 0.9 * a["ms"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--audit", action="store_true")
    parser.add_argument("--images", type=Path)
    parser.add_argument("--sections", type=Path)
    parser.add_argument("--cpus", nargs=4, type=int)
    parser.add_argument("--sequence", default="007")
    args = parser.parse_args()
    if args.audit:
        data = json.loads((args.root / "results.json").read_bytes())
    else:
        require(args.images and args.sections and args.cpus and len(args.sequence) == 3 and args.sequence.isdigit(),
                "Specify --images, --sections, --cpus and three-digit sequence")
        data = run(args.root.resolve(), args.images.resolve(), args.sections.resolve(), args.cpus, args.sequence)
    review.audit(data)
    report(data)
