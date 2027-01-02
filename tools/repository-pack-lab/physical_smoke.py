"""Small physical Repository controls for the published fixture budget and byte oracle."""

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from physical_oracle import Plan, verify
from physical_oracle.controls import run
from physical_oracle.packs import require


def exercise(dll, n, capacity):
    args = [str(n), str(capacity), "accelerated"]
    command = ["dotnet", str(dll), "repo-physical"]
    budget = json.loads(subprocess.check_output([*command, "plan", *args], timeout=30))
    bounds = Plan(n, capacity).bounds()
    for key in budget.keys() & bounds.keys():
        require(budget[key] == bounds[key], "Inconsistent geometry for " + key)
    # Large cells are plans only. Never allocate large fixtures in PR checks.
    if n > 5461:
        return {"planOnly": n, "packs": budget["packs"], "locations": budget["locations"]}
    with TemporaryDirectory() as tmp:
        path = Path(tmp)
        fixture = path / "repository"
        report = path / "result.json"
        raw = subprocess.check_output([*command, str(fixture), *args], timeout=90)
        report.write_bytes(raw)
        data = json.loads(raw)
        require(data["budget"] == budget, "Worker geometry changed")
        digest = sha256(raw).hexdigest()
        proof = verify(report, fixture, digest)
        history = [row["index"] for row in proof["history"]]
        for index in history:
            require(index["indexBytes"] <= budget["fullImageUpperBytes"], "GIX set exceeds plan")
        require(proof["segmentBytesRead"] <= bounds["segmentReadUpperBytes"], "GIX reads exceed plan")
        require(data["retainedFileBytes"] <= budget["repositoryAllowanceBytes"], "Repository exceeds plan")
        slots = [index["segments"] for index in history]
        if n == 5461:
            # One high L1 segment survives both compacted L0 windows.
            require(slots == [2, 3, 4, 3, 2], "Fixture did not preserve the independent range")
            negatives = 0
        else:
            negatives = run(report, fixture)["passed"]
            require(negatives >= 34, "Incomplete byte-oracle controls")
        return {"distinct": n, "slots": slots, "reportSha256": digest,
                "projection": proof["projection"], "rejected": negatives}


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Pass the built PackLab DLL.")
    dll = Path(sys.argv[1]).resolve(strict=True)
    for count, width in ((4096, 1024), (5461, 1024), (10_000_000, 50_000), (100_000_000, 50_000)):
        print(json.dumps(exercise(dll, count, width), sort_keys=True))
