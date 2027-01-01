"""One bounded Linux x64 trial per size. See REPO-GC-003 in the collection protocol."""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import resource
import subprocess
import tempfile
import time

LAB = Path(__file__).resolve().parent
ROOT = LAB.parents[1]
NAME = "REPO-GC-003"
FILES = [LAB / "V1JoinScale.cs", LAB / "V1SegmentScale.cs", Path(__file__).resolve(),
         ROOT / "src/ChunkShift.Repository/Collection/PackLiveness.cs",
         ROOT / "src/ChunkShift.Repository/Collection/LiveKeySet.cs",
         ROOT / "src/ChunkShift.Repository/Indexes/GlobalIndex.cs",
         ROOT / "src/ChunkShift.Repository/Catalogs/RepositoryReadView.cs"]
CASES = {1: (1, 45, 80), 10: (2, 90, 180), 100: (3, 300, 540)}


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def command(*args):
    return subprocess.check_output(args, cwd=ROOT, text=True).strip()


def check(row, parts):
    """External oracle uses only the fixed physical extents and five-pack ratio."""
    expected = {"physical": 1_000_000, "keys": 250_000, "images": 48_019_096,
                "packs": 250, "kept": 50, "replaced": 25, "retired": 175}
    for key, per_part in expected.items():
        if row[key] != per_part * parts:
            raise ValueError(f"{key} mismatch")
    old = 168 + 4000 * (24 + 36 + 1)
    new = 168 + 2000 * (24 + 36 + 1)
    counts = {"retiring": 200 * old, "reads": 25 * (old + 2000),
              "writes": 25 * new, "reclaim": 200 * old - 25 * new}
    if row["estimatedBytes"] != {key: value * parts for key, value in counts.items()}:
        raise ValueError("pack I/O estimate mismatch")
    extent = 34 * row["keys"]
    passes = {1: 1, 10: 2, 100: 3}[parts]
    if (row["runKeys"], row["temporaryPeak"], row["temporaryWrites"]) != (
            1_000_000, min(2, passes) * extent, passes * extent):
        raise ValueError("mark extent mismatch")
    if row["memory"]["peak"] > 1 << 30 or not 0 < row["statsAllocated"] <= 256 * row["packs"]:
        raise ValueError("resource envelope exceeded")
    for step in ("build", "mark", "join"):
        if row[step]["ms"] <= 0 or row[step]["cpuMs"] <= 0:
            raise ValueError("invalid trial clock")


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("parts", type=int, choices=CASES)
    parser.add_argument("--scratch", type=Path, required=True)
    parser.add_argument("--serial", type=int)
    args = parser.parse_args()
    parts = args.parts
    serial, cpu, wall = CASES[parts]
    serial = args.serial if args.serial is not None else serial
    if not 1 <= serial <= 999:
        parser.error("Use a unique serial between 1 and 999")
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        parser.error("This trial requires Linux x64")
    if command("git", "status", "--porcelain"):
        parser.error("Use a clean checkout and keep trial output outside it")
    src = command("git", "rev-parse", "HEAD")
    binary = LAB / "bin/Release/net10.0/ChunkShift.Repository.PackLab.dll"
    controls = {"DOTNET_PROCESSOR_COUNT": "2", "DOTNET_GCHeapHardLimit": "30000000"}
    fingerprints = {str(f.relative_to(ROOT)): digest(f) for f in FILES}
    now = datetime.now(timezone.utc)
    record = {
        "experiment": NAME, "issues": [12, 147],
        "run": f"{NAME}/RUN-{now:%Y%m%d}-{serial:03d}-{src[:7]}-linux-x64",
        "source": src, "dirty": False, "started": now.isoformat(),
        "inputs": fingerprints, "definition": sha256(json.dumps(fingerprints, sort_keys=True).encode()).hexdigest(),
        "binaries": {f.name: digest(f) for f in sorted(binary.parent.glob("ChunkShift*.dll"))},
        "sdk": command("dotnet", "--version"), "python": platform.python_version(),
        "host": platform.platform(), "cpu": next(x.split(":")[1].strip()
                                                 for x in Path("/proc/cpuinfo").read_text().splitlines()
                                                 if x.startswith("model name")),
        "command": f"dotnet {binary.name} gc-join <fresh> {parts}",
        "workload": "A, Fixed24 extent model, two locations per key, collapse alternates",
        "mode": "Release JIT, one fresh process", "controls": controls,
        "maxCpuSeconds": cpu, "maxWallSeconds": wall, "parts": parts,
    }

    def limit():
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu + 1))

    with args.output.open("x", encoding="utf-8") as out:
        started = time.monotonic()
        try:
            with tempfile.TemporaryDirectory(dir=args.scratch, prefix="join-") as work:
                child = subprocess.run(["dotnet", str(binary), "gc-join", str(Path(work) / "fixture"), str(parts)],
                                       timeout=wall, capture_output=True, text=True, preexec_fn=limit,
                                       env={**os.environ, **controls})
                record["exit"] = child.returncode
                if child.returncode != 0:
                    raise RuntimeError(child.stderr[-2000:] or f"exit {child.returncode}")
                record["result"] = json.loads(child.stdout)
                check(record["result"], parts)
            record["verdict"] = "passed"
        except Exception as error:
            record["verdict"] = "failed"
            record["reason"] = type(error).__name__ if isinstance(error, subprocess.TimeoutExpired) else str(error)
            raise
        finally:
            record["wallSeconds"] = time.monotonic() - started
            json.dump(record, out, indent=2)
            out.write("\n")


if __name__ == "__main__":
    run()
