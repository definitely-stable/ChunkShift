"""#145 short loopback HTTP Range transport trial and offline replay."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from statistics import median

import v1_first as first
import v1_http_audit as review
from v1_http_origin import Origin
import v1_ranges as prior
from v1_sections import STAGES
from v1_scale import BIN, DLL, REPO, metadata, require


def prepare(images, sections, g):
    split, joined = images / STAGES[str(g)], sections / str(g)
    inv, entries = prior.layouts()["real", g]
    header = prior.compare_files(split, joined, inv, entries)
    require(header == review.inputs()[str(g)], "Unexpected input images")
    paths = [joined / (header["pin"] + ".e2"), split / (header["catalog"] + ".gic")]
    paths.extend(split / (entry.digest.hex() + ".gix") for entry in entries)
    return {path.name: path for path in paths}


def execute(t, objects, query):
    header = review.inputs()[str(t.goal)]
    forecast = prior.forecast(t.goal, t.scenario, 0, t.reader)
    plan = review.groups(t, forecast["ranges"], review.waves(forecast["ranges"], t.k))
    target = next((name, offset) for group in plan for slot, name, offset, _ in group if slot == t.target) \
        if t.fault != "none" else None
    pin = "-" if t.reader == "direct" else header["pin"]
    with Origin(objects, t.delay, t.fault, target) as origin:
        sample = first.worker(DLL, "index-http", origin.url, header["catalog"], t.reader, pin,
                              str(t.k), t.action, query)
        require(origin.wait_idle(), "Origin still active after worker exit")
        sample.update(spec=t._asdict(), events=origin.events, originPeak=origin.peak, originActive=origin.active)
    return sample


def run(root, images, sections, cpus, sequence):
    allowed = os.sched_getaffinity(0)
    require(not root.is_relative_to(REPO) and len(cpus) == len(set(cpus)) == 4 and set(cpus) <= allowed,
            "Expected fresh external directory and four distinct allowed CPUs")
    root.mkdir(exist_ok=False, parents=True)
    os.sched_setaffinity(0, cpus)
    data = metadata(first.EXPERIMENT, sequence, [145], review.files())
    require(not data["dirty"] and all(data["commit"].encode() in path.read_bytes()
                                      for path in (DLL, BIN / first.ASSEMBLY)), "Use a clean Release build of this revision")
    data.update(sequence=sequence, affinity=sorted(os.sched_getaffinity(0)), referenceSha256=review.REFERENCE_PIN,
                inputs=review.inputs(), cases=[])
    objects = {g: prepare(images, sections, g) for g in review.GOALS}
    for t in review.planned():
        path = root / (t.scenario + ".keys")
        if not path.exists():
            path.write_bytes(review.oracle.workload(t.goal, t.scenario)[0])
        sample = execute(t, objects[t.goal], path)
        try:
            review.check_case(t, sample, data["binariesSha256"][first.ASSEMBLY])
        except Exception:
            (root / "failed.json").write_text(json.dumps(sample, indent=2))
            raise
        data["cases"].append(sample)
        if len(data["cases"]) % 10 == 0:
            print("verified workers", len(data["cases"]), flush=True)
    data["finishedUtc"] = datetime.now(timezone.utc).isoformat()
    (root / "results.json").write_text(json.dumps(data, separators=(",", ":")) + "\n")
    return data


def summary(data, g, scenario, delay, k, mode):
    cell = [w for w in data["cases"] if w["probe"] == "measure" and
            (w["spec"]["goal"], w["spec"]["scenario"], w["spec"]["delay"], w["parallel"], w["mode"])
            == (g, scenario, delay, k, mode)]
    w = cell[0]
    return dict(n=len(cell), gets=len(w["attempts"]), waves=len(w["waves"]), peak=w["originPeak"],
                bytes=w["verified"] + w["directoryBytes"], staging=w["staging"], resident=w["resident"],
                rss=max(map(first.peak, cell)),
                **{field: median(x["batch"][field] for x in cell) for field in ("ms", "cpuMs", "allocated")})


def report(data):
    print(data["runId"], len(data["cases"]), "HTTP cases verified")
    for cell in dict.fromkeys((t.goal, t.scenario, t.delay, t.k) for t in review.planned() if t.action == "measure"):
        stats = [summary(data, *cell, m) for m in prior.MODES]
        print(*cell, "A/e2/joined GETs", [s["gets"] for s in stats], "ms", [round(s["ms"], 2) for s in stats])
    a, _, b = (summary(data, 1, "dense", 8, 4, m) for m in prior.MODES)
    passed = b["gets"] * 2 <= a["gets"] and b["bytes"] == a["bytes"] + 64 and b["ms"] <= 0.9 * a["ms"]
    print("Dense HTTP follow-up screen", passed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--audit", action="store_true")
    parser.add_argument("--images", type=Path)
    parser.add_argument("--sections", type=Path)
    parser.add_argument("--cpus", nargs=4, type=int)
    parser.add_argument("--sequence", default="006")
    args = parser.parse_args()
    if args.audit:
        data = json.loads((args.root / "results.json").read_bytes())
    else:
        require(args.images and args.sections and args.cpus and len(args.sequence) == 3 and args.sequence.isdigit(),
                "Specify --images, --sections, --cpus and three-digit sequence")
        data = run(args.root.resolve(), args.images.resolve(), args.sections.resolve(), args.cpus, args.sequence)
    review.audit(data)
    report(data)
