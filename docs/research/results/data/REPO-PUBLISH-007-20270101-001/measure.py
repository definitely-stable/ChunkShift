"""One admission per process on the untouched G1 of this isolated physical fixture."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

MAPS = {"fit": 16 * 1024**2 + 8, "default": 16 * 1024**2, "spill": 12 * 1024**2}


def require(condition):
    if not condition:
        raise ValueError("Measurement control failed.")


def trial(parent, mode, lane, name, *extra):
    fixture = parent / "fixture" / "physical"
    prep = json.loads((parent / "prep" / "6.json").read_bytes())
    published = prep["phases"][-1]
    require(published["phase"] == "publish" and published["locations"] == 2_097_153)
    pins = [published[k] for k in ("generation", "root", "catalog")]
    temp = Path((parent / "tmp").read_text().strip())
    require(temp.is_dir() and not list(temp.iterdir()))
    env = dict(os.environ, DOTNET_PROCESSOR_COUNT="1", DOTNET_TieredCompilation="0",
               DOTNET_GCHeapHardLimit="30000000", TMPDIR=str(temp))
    dll = parent / "probe" / "ChunkShift.Repository.PackLab.dll"
    cmd = ["taskset", "-c", "4", "prlimit", "--cpu=179:180", "dotnet", dll, mode, fixture,
           str(MAPS[lane]), *pins, *extra]
    out = parent / "passes"
    out.mkdir(exist_ok=True)
    file = out / (name + ".json")
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    with file.open("xb") as stdout, file.with_suffix(".err").open("xb") as stderr:
        subprocess.run(cmd, stdout=stdout, stderr=stderr, env=env, check=True, timeout=360)
    run = json.loads(file.read_bytes())
    require([run[k] for k in ("generation", "root", "catalog")] == pins and run["map"] == MAPS[lane])
    require(run["image"] == published["detail"]["indexBytes"] and not list(temp.iterdir()))
    print(stamp, name, run["result"], flush=True)
    return run["result"]


def measure(parent):
    for i, lane in enumerate(("fit", "default", "spill", "spill", "default", "fit"), 1):
        trial(parent, "admit", lane, f"{i:02}-{lane}")
    for lane in MAPS:
        trial(parent, "coverage", lane, f"coverage-{lane}")


def negative(parent):
    model = json.loads((parent / "model.json").read_bytes())
    target, = model["lanes"]["default"]["deferredPacks"]
    require(target in model["lanes"]["spill"]["deferredPacks"])
    path = parent / "fixture" / "negative-control"
    result = trial(parent, "inject", "default", "inject", path, target)
    for lane in MAPS:
        trial(parent, "reject", lane, f"reject-{lane}", path, result["falseCatalog"])


if __name__ == "__main__":
    action = {"measure": measure, "negative": negative}[sys.argv[1]]
    action(Path(sys.argv[2]).resolve())
