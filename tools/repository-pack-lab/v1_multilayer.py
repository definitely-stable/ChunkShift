"""Paired warm direct-A lookup trial and replay for REPO-LOC-002."""
import argparse
import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import statistics
import subprocess
import tempfile

PROFILES = {"stable": [1], "sparse": [127, 79, 1, 257], "overlap": [2, 3, 1, 5], "ties": [1] * 4}
LENGTHS = (64, 4096, 131072)
ORDER = ("base", "candidate", "candidate", "base")
LAB = Path("tools/repository-pack-lab")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def fingerprint():
    return hashlib.sha256(Path(__file__).read_bytes() + Path(__file__).with_name("V1Multilayer.cs").read_bytes()).hexdigest()


def run(args):
    env = dict(DOTNET_PROCESSOR_COUNT="1", DOTNET_TieredCompilation="0")
    result = dict(protocol=fingerprint(), host=platform.platform(), arch=platform.machine(),
                  sdk=subprocess.check_output(["dotnet", "--version"], text=True).strip(),
                  runtimes=subprocess.check_output(["dotnet", "--list-runtimes"], text=True).splitlines(),
                  environment=env, runs=[])
    args.out.mkdir()
    for serial, lane in enumerate(ORDER, 1):
        tree, build = getattr(args, lane)
        dll = build / "bin/ChunkShift.Repository.PackLab/release/ChunkShift.Repository.PackLab.dll"
        require(not subprocess.check_output(["git", "status", "--porcelain"], cwd=tree), "Dirty source")
        rev = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tree, text=True).strip()
        require((tree / LAB / "V1Multilayer.cs").read_bytes() ==
                Path(__file__).with_name("V1Multilayer.cs").read_bytes(), "Inconsistent lab")
        run_id = f"REPO-LOC-002/RUN-{args.date}-{args.first+serial-1:03d}-{rev[:7]}-linux-x64"
        now = datetime.datetime.now(datetime.UTC).isoformat()
        with tempfile.TemporaryDirectory() as output:
            command = ["dotnet", str(dll.resolve()), "index-multilayer", str(Path(output) / "index")]
            rows = json.loads(subprocess.check_output(command, cwd=tree, env=os.environ | env, timeout=90))
        result["runs"].append(dict(id=run_id, lane=lane, started=now, revision=rev,
                                   dllSha256=hashlib.sha256(dll.read_bytes()).hexdigest(), rows=rows))
        (args.out / "results.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def audit(data):
    require(data["protocol"] == fingerprint(), "Wrong protocol")
    runs = data["runs"]
    require(tuple(r["lane"] for r in runs) == ORDER, "Expected ABBA")
    require(len({r["id"] for r in runs}) == 4, "Duplicate run")
    for run in runs:
        require(run["revision"][:7] in run["id"] and len(run["rows"]) == 12, "Invalid run")
        require(all((r["revision"], r["dllSha256"]) == (run["revision"], run["dllSha256"])
                    for r in runs if r["lane"] == run["lane"]), "Lane changed")
    for index, (profile, length) in enumerate((p, n) for p in PROFILES for n in LENGTHS):
        strides = PROFILES[profile]
        hits = value = 0
        for query in range(length):
            if query % 7 == 6:
                continue
            rank = query * (131072 // length)
            for stride in strides:
                if rank % stride == 0:
                    hits += 1
                    value += (query + 1) * (rank // stride % 4000 + 1)
        rows = [r["rows"][index] for r in runs]
        require(len({r["catalog"] for r in rows}) == 1, "Different catalogs")
        resident = 0
        for stride in strides:
            count = 1 + 131071 // stride
            resident += 96 + 62 * count + 76 * ((count + 3999) // 4000)
        for row in rows:
            require((row["profile"], row["length"], row["repeats"], row["expected"], row["oracle"],
                     row["segmentsOpened"], row["residentImageBytes"]) ==
                    (profile, length, max(2, 131072 // length), hits, value, len(strides), resident), "Wrong result")
            require(len(row["samples"]) == 3 and all(math.isfinite(s["ms"]) and s["ms"] > 0 and
                    math.isfinite(s["cpuMs"]) and s["cpuMs"] >= 0 and s["allocated"] >= 0
                    for s in row["samples"]), "Invalid sample")
        medians = [statistics.median(s["ms"] for s in row["samples"]) for row in rows]
        allocations = [max(s["allocated"] for s in row["samples"]) for row in rows]
        print(profile, length, "paired ratios", round(medians[1] / medians[0], 3),
              round(medians[2] / medians[3], 3), "resident", resident, "allocated", *allocations)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit", type=Path)
    parser.add_argument("--base", nargs=2, type=Path)
    parser.add_argument("--candidate", nargs=2, type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--first", type=int, default=1)
    parser.add_argument("--date", default=datetime.date.today().strftime("%Y%m%d"))
    options = parser.parse_args()
    audit(json.loads(options.audit.read_text()) if options.audit else run(options))
