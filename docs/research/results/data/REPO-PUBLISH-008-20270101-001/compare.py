"""Pair two Repository assemblies on the original REPO-PUBLISH-007 fixture."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

PREVIOUS = Path(__file__).resolve().parent.parent / "REPO-PUBLISH-007-20270101-001"
MAPS = {"default": 16 * 1024**2, "fit": 16 * 1024**2 + 8, "spill": 12 * 1024**2}
ORDER = {"default": "ABBA", "fit": "BAAB", "spill": "ABBA"}
DLL = "ChunkShift.Repository.PackLab.dll"
LIB = "ChunkShift.Repository.dll"


def require(condition):
    if not condition:
        raise ValueError("Physical coverage comparison failed.")


def read(path):
    return json.loads(path.read_bytes())


def check(data):
    model = data["model"]
    reference = data["reference"]
    require(data["assemblies"]["A"] != data["assemblies"]["B"])
    require(model["locations"] == 2_097_153 and model["imageBytes"] == 130_039_926)
    require(len(data["runs"]) == 18)
    pos = 0
    for lane, order in ORDER.items():
        subset = data["runs"][pos:pos + 4]
        require("".join(row["assembly"] for row in subset) == order)
        for row in subset:
            run = row["raw"]
            r = run["result"]
            require(run["map"] == MAPS[lane] and run["mode"] == "admit")
            require(r["decoded"] == 4 * model["locations"] and r["inherited"] == 0)
            require(r["peakRss"] <= 1 << 30 and r["imageBytes"] == r["parsedBytes"] == model["imageBytes"])
        pos += 4
    for mode in ("coverage", "reject"):
        for lane in ORDER:
            row = data["runs"][pos]
            require(row["assembly"] == "B" and row["raw"] == reference[f"{mode}-{lane}"])
            result = row["raw"]["result"]
            if mode == "coverage":
                expected = model["lanes"][lane]
                require(result["Runs"] == expected["runs"])
                require(result["SpillBytesWritten"] == result["PeakTemporaryBytes"] == expected["spillBytes"])
            else:
                require(result["rejected"] and result["falseCatalog"] != model["catalog"])
            pos += 1
    for row in data["runs"]:
        require(all(row["raw"][k] == model[k] for k in ("generation", "root", "catalog")))
    print("All 12 measured admissions and six controls agree with the original fixture.")


def compare(parent, library, output):
    output.mkdir(mode=0o700)
    a, b = parent / "probe", output / "probe"
    shutil.copytree(a, b)
    shutil.copyfile(library, b / LIB)
    fixture = parent / "fixture" / "physical"
    base = read(parent / "model.json")
    pins = [base[k] for k in ("generation", "root", "catalog")]
    ref = {f.stem: read(f) for f in (parent / "passes").glob("*.json")
           if f.stem.startswith(("coverage-", "reject-"))}
    negative = read(parent / "passes" / "inject.json")["result"]["falseCatalog"]
    shadow = parent / "fixture" / "negative-control"
    files = {"A": a / LIB, "B": b / LIB, "worker": a / DLL, "core": a / "ChunkShift.dll"}
    hashes = {k: sha256(p.read_bytes()).hexdigest() for k, p in files.items()}
    require(hashes["A"] != hashes["B"])
    runs = []
    limit = ["taskset", "-c", "4", "prlimit", "--cpu=179:180"]
    with tempfile.TemporaryDirectory(dir="/dev/shm") as temp:
        env = dict(os.environ, DOTNET_PROCESSOR_COUNT="1", DOTNET_TieredCompilation="0",
                   DOTNET_GCHeapHardLimit="30000000", TMPDIR=temp)

        def one(mode, lane, assembly, *extra):
            label = f"{len(runs) + 1:02}-{mode}-{lane}-{assembly}"
            dll = (a if assembly == "A" else b) / DLL
            cmd = limit + ["dotnet", dll, mode, fixture, str(MAPS[lane]), *pins, *extra]
            stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            raw = subprocess.check_output(cmd, env=env, timeout=360)
            (output / (label + ".json")).write_bytes(raw)
            row = json.loads(raw)
            require(not list(Path(temp).iterdir()))
            print(label, row["result"], flush=True)
            runs.append(dict(startUtc=stamp, assembly=assembly, raw=row, rawSha256=sha256(raw).hexdigest()))

        for lane, order in ORDER.items():
            for assembly in order:
                one("admit", lane, assembly)
        for lane in ORDER:
            one("coverage", lane, "B")
        for lane in ORDER:
            one("reject", lane, "B", shadow, negative)
    replay = subprocess.check_output(limit + ["--as=1073741824", sys.executable, "-B",
                                             PREVIOUS / "coverage.py", parent], timeout=360)
    require(json.loads(replay) == base)
    data = dict(assemblies=hashes, runs=runs, model=base, reference=ref)
    (output / "comparison.json").write_text(json.dumps(data, indent=2) + "\n")
    check(data)


if __name__ == "__main__":
    if len(sys.argv) == 2:
        check(read(Path(sys.argv[1])))
    else:
        compare(*(Path(p).resolve() for p in sys.argv[1:]))
