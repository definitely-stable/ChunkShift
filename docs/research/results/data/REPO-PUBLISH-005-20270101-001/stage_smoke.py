"""Small continuation controls for the optional split worker. Takes a DLL and a new private directory."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys


def require(condition, context):
    if not condition:
        raise ValueError(context)


def check(worker, directory):
    directory.mkdir()
    fixture = directory / "fixture"
    receipt = fixture / ".physical.json"
    n, capacity, crc = 4096, 1024, "accelerated"
    checks, accepted = [], []

    def step(stage, previous, *, count=n, width=capacity, backend=crc, seconds=30, reject=None):
        command = ["dotnet", worker, "repo-physical", fixture, str(count), str(width),
                   backend, stage, previous, str(seconds)]
        before = receipt.read_bytes() if receipt.exists() else None
        process = subprocess.run(command, capture_output=True, timeout=seconds + 35)
        if reject:
            require(process.returncode == 1 and not process.stdout and process.stderr, reject)
            require(receipt.read_bytes() == before, f"{reject} changed receipt")
            checks.append(reject)
            return
        require(process.returncode == 0, process.stderr.decode())
        data = json.loads(process.stdout)
        require(data["stage"] == stage and data["prior"] == previous, "Broken sequence")
        require(data["checkpoint"] == sha256(receipt.read_bytes()).hexdigest(), "Receipt digest")
        limits = data["budget"]
        require(data["peakRss"] <= limits["rssReviewBytes"], "Memory ceiling")
        require(data["retainedFileBytes"] <= limits["repositoryAllowanceBytes"], "Disk allowance")
        if stage == "prepare":
            require(data["phases"][-1]["detail"]["frames"] <= limits["maxCohortFrames"], "Group size")
        if stage == "recover":
            require(data["peakSortBytes"] == (n + 1) * 92, "Sort peak")
        (directory / f"{len(accepted):02}-{stage}.json").write_bytes(process.stdout)
        accepted.append(data)
        return data["next"], data["checkpoint"]

    stage, pin = step("prepare", "start")
    require(stage == "prepare", "First group")
    step(stage, pin, reject="wrong capacity", width=2048)
    step(stage, pin, reject="wrong count", count=8192)
    step(stage, pin, reject="wrong CRC", backend="portable")
    step("publish", pin, reject="skipped stage")
    step(stage, pin, reject="invalid budget", seconds=0)
    step(stage, "0" * 64, reject="wrong pin")
    step(stage, "start", reject="overwriting existing fixture")
    pack = next(fixture.glob("*.pack"))
    for path, pos, label in [(receipt, 1, "damaged receipt"), (pack, 64, "changed pack body")]:
        raw = path.read_bytes()
        try:
            path.write_bytes(raw[:pos] + bytes([raw[pos] ^ 1]) + raw[pos + 1:])
            step(stage, pin, reject=label)
        finally:
            path.write_bytes(raw)

    stale = pin
    stage, pin = step(stage, pin)
    step(stage, stale, reject="stale pin")
    while stage != "done":
        require(len(accepted) < 14, "Stage cycle")
        stage, pin = step(stage, pin)
        if stage == "append":
            ref = fixture / "ref-main.head"
            ref.rename(directory / "head")
            try:
                step(stage, pin, reject="missing prior head")
            finally:
                (directory / "head").rename(ref)
    require(len(accepted) == 14, "Wrong number of transitions")
    step("queries", pin, reject="already complete")

    proc = subprocess.run(["dotnet", worker, "repo-physical", directory / "full", str(n), str(capacity), crc],
                          capture_output=True, timeout=60, check=True)
    (directory / "full.json").write_bytes(proc.stdout)
    full = json.loads(proc.stdout)
    final = accepted[-1]
    require(final["restoredBytes"] == n * 4, "Logical length")
    for field in ("sha256", "projection", "restoredBytes"):
        require(final[field] == full[field], field)

    def queries(run):
        return [[item.get(k) for k in ("operation", "count", "value", "matches", "opens", "bytes")]
                for item in run["queries"]]

    def phases(runs):
        return [(p["phase"], p["root"], p["catalog"]) for data in runs for p in data["phases"]
                if p["phase"] not in ("resume", "create")]

    require(queries(final) == queries(full), "Different query results")
    require(phases(accepted) == phases([full]), "Different roots or catalogs")
    return dict(stages=len(accepted), rejected=checks, sha256=final["sha256"],
                projection=final["projection"], modeEquality=True)


if __name__ == "__main__":
    print(json.dumps(check(*map(Path, sys.argv[1:]))))
