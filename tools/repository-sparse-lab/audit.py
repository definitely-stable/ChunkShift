"""Verify the frozen screen's ledgers and process boundaries using retained evidence."""

from hashlib import sha256
import json
from pathlib import Path
from statistics import median
import sys


def require(value):
    if not value:
        raise ValueError("Invalid E3 ledger")


def audit(data):
    require(data["dirty"] is False and data["status"] == "verified" and data["baseUnchanged"] and data["allEqual"])
    require(data["experiment"] == "REPO-REMOTE-003" and data["issue"] == 148 and data["samples"] == 4)
    require(data["commit"][:7] in data["run"] and len(data["commit"]) == 40)
    require(sha256(json.dumps(data["source"], sort_keys=True).encode()).hexdigest() == data["definitionSha256"])
    fixture = data["fixture"]
    require(fixture["first"] != fixture["second"] and fixture["tail"] == 257 and fixture["width"] == 65536)
    require(fixture["seedHits"] > 0 and fixture["firstBytes"] > fixture["secondBytes"] > 0)
    modes = ("dense", "fresh-sparse", "clone", "copy-punch")
    require(len(data["rows"]) == 16)
    length = 2097409
    zero_bytes = 524545
    for i, row in enumerate(data["rows"]):
        mode = row["mode"]
        require(row["round"] == i // 4 + 1 and row["position"] == i % 4 + 1 and mode == modes[(i // 4 + i % 4) % 4])
        require(row["sha256"] == fixture["second"] and row["allocated"] == 512 * row["blocks"])
        require(row["cpuNs"] > 0 and row["wallNs"] > 0)
        seeded = mode == "copy-punch" or (mode == "clone" and row["fallback"] is None)
        require((row["cloneNs"] is not None) == (mode == "clone"))
        require(row["reused"] == (20 * 65536 if seeded else 0))
        require(row["skipped"] == (zero_bytes if mode == "fresh-sparse" else 0))
        require(row["zeroWritten"] + row["skipped"] + row["punched"] == zero_bytes)
        require((seeded and row["punchFallback"] is not None) or row["punched"] == (zero_bytes if seeded else 0))
        expected = 4 * 65536 + row["zeroWritten"] + (0 if seeded else 20 * 65536)
        require(row["writeBytes"] == expected + (length if mode == "copy-punch" else 0))
    cases = data["controls"]
    require(len(cases) == 34)
    for mode in ("clone", "fresh-sparse", "copy-punch"):
        cuts = ("created", "ready", "midwrite", "staged", "checked", "renamed", "synced")
        for i, cut in enumerate(cuts):
            require(dict(control="SIGKILL", cut=cut, mode=mode, outcome="new" if i >= 5 else "old",
                         pending=i < 5) in cases)
    outcomes = {r["control"]: r["outcome"] for r in cases if r["control"] != "SIGKILL"}
    require(outcomes == {**dict.fromkeys(("cancel-created", "cancel-midwrite", "cancel-checked"), "InterruptedError"),
                         **dict.fromkeys(("stale-base", "mutated-base", "bad-output", "new-output",
                                          "different-temp"), "ValueError"),
                         "busy": "BlockingIOError", "collision": "FileExistsError", "io": "OSError",
                         "no-punch": "verified", "unsupported": "verified"})
    for mode in modes:
        rows = [r for r in data["rows"] if r["mode"] == mode]
        print(mode)
        for key in ("wallNs", "cpuNs", "cloneNs", "writeBytes", "write_bytes", "cancelled_write_bytes",
                    "allocated", "holeBytes", "dataRuns", "extents", "shared", "uncertain"):
            values = [r.get(key) for r in rows]
            if None not in values:
                print(f"  {key} min={min(values)} median={median(values)} max={max(values)}")
    print("All 16 samples and 34 controls pass")


if __name__ == "__main__":
    audit(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")))
