"""Invoke from a clean engineering checkout, after packaging the exact os/h0 controls."""
import argparse, datetime, json, subprocess, sys
from pathlib import Path
src = Path(__file__).resolve().parent
sys.path.insert(0, str(Path("benchmarks/core012").resolve()))
from hosts import sha, write, packages, binary, require

parser = argparse.ArgumentParser()
for name in "out", "packs", "feed", "corpus":
    parser.add_argument("--"+name, type=Path, required=True)
parser.add_argument("--number", type=int, required=True)
a = parser.parse_args()
a.out = a.out.resolve()
a.out.mkdir()
commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
require(not subprocess.check_output(["git", "status", "--porcelain"]), "worktree modified")
file = (a.corpus / "seq-64.bin").resolve()
finger = json.loads(Path("benchmarks/core012/inputs.json").read_bytes())[file.name]
require([file.stat().st_size, sha(file)] == finger, "unexpected pilot input")
ids = {}
info = {"commit":commit, "input":finger, "code":{f:sha(src/f) for f in ("Allocation.cs", "run.py")}, "runs":[]}
for lane,version in (("h0","3.0.2"),("os","3.1.0")):
    folder = a.packs / lane
    pair = json.loads((folder/"pair.json").read_bytes())
    require(pair["blake"] == version and pair["zstd"] == "0.8.8", "incorrect controls")
    require(pair["revision"] == "b81d16bdb92457276d3bcf3c1ff11adb209142e5", "wrong revision")
    app = a.out / lane
    ids[lane] = packages.build(app, a.feed, folder/"feed", pair["version"], version, pair["zstd"],
                               sources=(src/"Allocation.cs",))
    archives = json.loads((app / "packages.json").read_bytes())
    for name,p in pair["packages"].items():
        require(archives[name+"/"+pair["version"]] == p["sha256"], "substituted package")
    info[lane] = dict(archives=archives, expected=ids[lane])
keys = set()
for tfm in packages.TFMS:
    for rep in range(3):
        for lane in (("h0","os") if rep%2 == 0 else ("os","h0")):
            exe = binary(a.out/lane,tfm)
            now = datetime.datetime.now(datetime.timezone.utc)
            id = f"CORE011-HASH-001/RUN-{now:%Y%m%d}-{a.number:03d}-{commit[:7]}-linux-x64"
            target = a.out/f"{a.number}.json"
            with target.open("x") as f:
                subprocess.run(["dotnet",str(exe),str(file)], check=True, stdout=f)
            r = json.loads(target.read_bytes())
            packages.check_runtime(tfm,exe,r,ids[lane][tfm])
            require(r["rid"] == "linux-x64" and r["input"] == finger[1], "wrong input or host")
            require([v["blake"] for v in r["rows"]] == [True,False], "wrong suites")
            keys.add(tuple((v["ordered"], v["records"], v["batches"]) for v in r["rows"]))
            require(len(keys) == 1, "output mismatch")
            info["runs"].append(dict(id=id, started=now.isoformat(), lane=lane, tfm=tfm, rep=rep,
                                     sha256=sha(target), result=r))
            print(id,lane,tfm,[(v["library"],v["scanner"]) for v in r["rows"]], flush=True)
            a.number += 1
write(a.out / "allocation.json",info)
