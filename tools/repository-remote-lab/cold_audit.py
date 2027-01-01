"""Offline byte and request oracle for REPO-REMOTE-007. Never contact an endpoint."""
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

import audit as control
from audit import LANES, LIMIT, PIN, SMALL, payloads, redacted, require

EXPERIMENT = "REPO-REMOTE-007"
DATA = Path(__file__).resolve().parents[2] / "docs/research/results/data"
ORIGINAL_SHA = "b2940eb83ab07b191df6c05e6b29671aa2ac60eb33739364c5afaef240d1f606"
CONTROL_SHA = "c6f8a2d4bcfc3c526bd3502294b46951f4687ef27ca10418b15a4bfd08930726"
CONTROLS = {
    ORIGINAL_SHA: DATA / "REPO-REMOTE-006-20270101-001/local-commit.json",
    CONTROL_SHA: DATA / "REPO-REMOTE-006-20270101-002/local-commit.json",
}
CAPS = {"wide": LIMIT, "split": SMALL}
OUTPUTS = ("first", "repeat", "seeded")
RESTORE = ("limit length occurrences frames input_hits packs intervals requests received_bytes "
           "short_span long_span proof_bytes peak overlap_mask elapsed_us")
FIELDS = dict(runtime="major minor patch", cold=PIN, warm=PIN, **dict.fromkeys(OUTPUTS, RESTORE))


def archived(digest=CONTROL_SHA):
    require(digest in CONTROLS)
    raw = CONTROLS[digest].read_bytes()
    require(sha256(raw).hexdigest() == digest)
    record = json.loads(raw)
    control.decision(record)
    return record


def parse_row(rows, columns):
    name, *values = columns
    require(name in FIELDS and name not in rows)
    fields = FIELDS[name].split()
    require(len(values) == len(fields) and
            all(v.isascii() and v.isdecimal() and len(v) <= 10 for v in values))
    rows[name] = dict(zip(fields, map(int, values), strict=True))


def audit(rows, grants, baseline, cap):
    require(set(rows) == set(FIELDS) and rows["runtime"] == baseline["runtime"])
    for name, row in rows.items():
        require(set(row) == set(FIELDS[name].split()))
        require(all(type(v) is int and 0 <= v < (1 << 31) for v in row.values()))
        if name != "runtime":
            require(0 < row["elapsed_us"] <= 150_000_000)

    fixture = baseline["fixture"]
    size = fixture["second_bytes"]
    spans = sorted([fixture["split"], size - fixture["split"]])
    calls = sum((length + cap - 1) // cap for length in spans)
    matched = baseline["file2" if cap == LIMIT else "split2"]
    require(calls == matched["requests"] and matched["received_bytes"] == size)
    require(grants == {"immutable_gets": 7 + 2 * calls, "ref_gets": 4, "pack_gets": 2 * calls})

    def exact(name, *values):
        fields = FIELDS[name].split()
        require(tuple(rows[name][key] for key in fields[:len(values)]) == values)

    cold = baseline["advance2"]["verified_bytes"] - fixture["original_pack"] - fixture["added_pack"] + 256
    require(cold == baseline["delta2"]["downloaded_bytes"] + fixture["shared_metadata"])
    # The control cache carries both GICs. The cold G2 cache omits the one-slot G1 GIC.
    index = baseline["cold1"]["index_bytes"] + baseline["delta2"]["index_bytes"] - (64 + 112 + 32)
    exact("cold", 0, 7, 2, cold, index)
    exact("warm", 7, 0, 2, 256, 0)
    frames = fixture["shared_frames"] + fixture["added_frames"]
    for phase in ("first", "repeat"):
        exact(phase, cap, size, frames, frames, 0, 2, 2, calls, size, *spans, 0)
        row = rows[phase]
        require(1 <= row["peak"] <= 2 and row["overlap_mask"] < 1 << calls and
                bool(row["overlap_mask"]) == (row["peak"] == 2))
    exact("seeded", cap, size, frames, frames, frames, 0, 0, 0, 0, 0, 0, 0, 0, 0)


def files(work, rows):
    require({p.name for p in work.iterdir()} == {"metadata", *(name + ".bin" for name in OUTPUTS)})
    expected = payloads()[1]
    for name in OUTPUTS:
        with (work / (name + ".bin")).open("rb") as stream:
            require(stream.read(len(expected) + 1) == expected)
    cache = work / "metadata"
    total = index = 0
    known = {cache / ".chunkshift-metadata-v1"}
    for suffix, count in (("gen", 1), ("root", 1), ("csm", 2), ("gix", 2), ("gic", 1)):
        objects = list(cache.rglob("*." + suffix))
        require(len(objects) == count)
        known.update(objects)
        size = sum(p.stat().st_size for p in objects)
        total += size
        if suffix in ("gix", "gic"):
            index += size
    require({p for p in cache.rglob("*") if p.is_file()} == known)
    require(index == rows["cold"]["index_bytes"] and total + 256 == rows["cold"]["downloaded_bytes"])


def compare(lanes, prior):
    require(set(lanes) == set(LANES))
    control.compare({name: lane["control"] for name, lane in lanes.items()})
    for name, lane in lanes.items():
        require(lane["passed"] is True and "failure" not in lane)
        require(lane["processes"] == 3 and lane["isolated"] is True and set(lane["readers"]) == set(CAPS))
        # Cross-check the live control against the other archived fixture as well as its peer.
        control.compare({**prior["lanes"], name: lane["control"]})
        for case, cap in CAPS.items():
            trial = lane["readers"][case]
            require(trial["passed"] is True and "failure" not in trial)
            audit(trial["rows"], trial["grants"], lane["control"]["rows"], cap)


def decision(record):
    prior = archived(record["control_sha256"])
    require(record["experiment_id"] == EXPERIMENT and record["issues"] == [13, 148])
    require(record["dirty_tree"] is False and record["development_only"] is False and record["passed"] is True)
    commit = record["commit"]
    started = datetime.fromisoformat(record["started_utc"])
    prefix = f"{EXPERIMENT}/RUN-{started:%Y%m%d}-"
    require(re.fullmatch(r"[a-f0-9]{40}", commit) is not None)
    require(re.fullmatch(prefix + r"(?!000)[0-9]{3}-" + commit[:7] + r"-linux-x64", record["run_id"]) is not None)
    require(record["providers_sha256"] == prior["providers_sha256"])
    require(set(record["assemblies_sha256"]) == set(prior["assemblies_sha256"]))
    for digest in (record["definition_sha256"], *record["assemblies_sha256"].values()):
        require(re.fullmatch(r"[a-f0-9]{64}", digest) is not None)
    for key in ("mode", "dotnet_processors", "seaweedfs", "miniflare", "workerd", "botocore",
                "workerd_sha256", "weed_sha256"):
        require(record["environment"][key] == prior["environment"][key])
    require(record["environment"].get("ws") == prior["environment"].get("ws"))
    require(record["workload"] == {**prior["workload"], "id": "local-cold-read-v1"})
    compare(record["lanes"], prior)


if __name__ == "__main__":
    try:
        require(len(sys.argv) == 2)
        text = Path(sys.argv[1]).read_text(encoding="utf-8")
        redacted(text)
        decision(json.loads(text))
    except Exception:
        sys.exit("Cold decision record rejected")
    print("Both providers passed the control and both fresh readers")
