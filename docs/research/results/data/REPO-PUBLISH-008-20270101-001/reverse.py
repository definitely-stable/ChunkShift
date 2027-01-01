"""One opposite-order diagnostic for the two discordant timing comparisons."""
from pathlib import Path
import json
import os
import resource
import subprocess
import sys
import tempfile
import time

from compare import DLL, LIB, MAPS, read, require, sha256


def check(records, primary):
    require(len(records) == 8)
    for i, row in enumerate(records):
        lane = "default" if i < 4 else "fit"
        raw = row["raw"]
        require(row["assembly"] == "BAABABBA"[i] and raw["mode"] == "admit" and raw["map"] == MAPS[lane])
        require(all(raw[k] == primary["model"][k] for k in ("generation", "root", "catalog")))
        r = raw["result"]
        require(r["decoded"] == 4 * primary["model"]["locations"] and r["inherited"] == 0)
        require(r["peakRss"] <= 1 << 30 and r["imageBytes"] == r["parsedBytes"] == primary["model"]["imageBytes"])


def repeat(parent, paired):
    primary = read(paired / "comparison.json")
    pins = [primary["model"][k] for k in ("generation", "root", "catalog")]
    probes = {"A": parent / "probe", "B": paired / "probe"}
    for variant, path in probes.items():
        require(sha256((path / LIB).read_bytes()).hexdigest() == primary["assemblies"][variant])
        require(sha256((path / DLL).read_bytes()).hexdigest() == primary["assemblies"]["worker"])
    records = []
    with tempfile.TemporaryDirectory(dir="/dev/shm") as temp:
        env = dict(os.environ, DOTNET_PROCESSOR_COUNT="1", DOTNET_TieredCompilation="0",
                   DOTNET_GCHeapHardLimit="30000000", TMPDIR=temp)
        for lane, order in (("default", "BAAB"), ("fit", "ABBA")):
            for assembly in order:
                dll = probes[assembly] / DLL
                cmd = ["taskset", "-c", "4", "prlimit", "--cpu=179:180", "dotnet", dll, "admit",
                       parent / "fixture" / "physical", str(MAPS[lane]), *pins]
                start = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                before = resource.getrusage(resource.RUSAGE_CHILDREN)
                raw = subprocess.check_output(cmd, env=env, timeout=360)
                after = resource.getrusage(resource.RUSAGE_CHILDREN)
                require(not list(Path(temp).iterdir()))
                r = json.loads(raw)
                print(lane, assembly, r["result"], flush=True)
                records.append(dict(startUtc=start, assembly=assembly, raw=r, rawSha256=sha256(raw).hexdigest(),
                                    voluntary=after.ru_nvcsw - before.ru_nvcsw,
                                    involuntary=after.ru_nivcsw - before.ru_nivcsw))
    check(records, primary)
    with (paired / "reverse.json").open("x") as out:
        out.write(json.dumps(records, indent=2) + "\n")


if __name__ == "__main__":
    if len(sys.argv) == 2:
        data = read(Path(sys.argv[1]))
        check(data["reverse"], data)
    else:
        repeat(*(Path(p).resolve() for p in sys.argv[1:]))
