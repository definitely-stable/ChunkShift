"""Build and qualify isolated paired measurement hosts. Use Python >= 3.11."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "tools/release-compat"))
import packages
from packages import require, sha, write

SOURCES = tuple(HERE / f for f in ("Measure.cs", "Core.cs", "Patching.cs", "Pilot.cs"))
INPUTS = HERE / "inputs.json"
BASELINE = {"version": "0.1.1", "blake": "3.0.2", "zstd": "0.8.8"}


def verify_inputs(root):
    require(sha(INPUTS) == sha(root / "inputs.json"), "unexpected corpus")
    manifest = json.loads(INPUTS.read_bytes())
    for name, info in manifest.items():
        path = root / name
        if name != "tree":
            require([path.stat().st_size, sha(path)] == info, f"input drift: {name}")
    files = sorted((root / "tree").glob("*.bin"))
    entries = json.loads((root / "tree.json").read_bytes())
    require(len(files) == len(entries) == manifest["tree"][1], "incomplete tree")
    for n, (path, (_, expected, size)) in enumerate(zip(files, entries, strict=True)):
        data = path.read_bytes()
        blob = hashlib.sha1(f"blob {size}\0".encode() + data, usedforsecurity=False).hexdigest()
        require(path.name == f"{n:04}.bin" and len(data) == size and blob == expected, f"tree drift: {n}")


def inputs():
    return {f.name: sha(f) for f in (*SOURCES, packages.SOURCE / "Consumer.csproj", packages.CONFIG, INPUTS)}


def binary(host, tfm):
    return host / f"app/bin/Release/{tfm}/Consumer.dll"


def build(args, lane):
    out = args.hosts / lane
    require(not out.exists(), f"refuse to overwrite {out}")
    if lane == "published":
        pair = BASELINE
        source = args.feed
    else:
        pair = json.loads((args.packs / lane / "pair.json").read_bytes())
        source = args.packs / lane / "feed"
    expected = packages.build(out, args.feed, source, pair["version"], pair["blake"], pair["zstd"],
                              sources=SOURCES)
    archives = json.loads((out / "packages.json").read_bytes())
    if lane != "published":
        for name, entry in pair["packages"].items():
            require(archives[name + "/" + pair["version"]] == entry["sha256"], "substituted package")
    write(out / "host.json", {"inputs": inputs(), "pair": pair, "expected": expected,
                               "binary": {tfm: sha(binary(out, tfm)) for tfm in packages.TFMS}})


def execute(host, tfm, corpus, case, directory, *, suite=None, repeat=None):
    spec = json.loads((host / "host.json").read_bytes())
    app = binary(host, tfm)
    require(spec["inputs"] == inputs() and spec["binary"][tfm] == sha(app), "stale consumer build")
    command = ["dotnet", str(app), str(corpus), case]
    directory.mkdir(parents=True, exist_ok=False)
    if case != "pilot":
        scratch = directory / "data"
        scratch.mkdir()
        command.extend([suite, str(repeat), str(scratch)])
    write(directory / "command.json", command)
    with (directory / "stdout.log").open("xb") as log, (directory / "stderr.log").open("xb") as error:
        start = time.perf_counter()
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=error, cwd=directory) as process:
            line = process.stdout.readline()
            launch = time.perf_counter() - start
            log.write(line)
            for data in process.stdout:
                log.write(data)
            status = process.wait()
    write(directory / "exit.json", {"status": status, "startupSeconds": launch})
    require(status == 0 and line.strip() == b"ready", f"consumer failure in {directory}")
    rows = [json.loads(row) for row in (directory / "stdout.log").read_bytes().splitlines()[1:]]
    runtime = rows.pop(0)
    packages.check_runtime(tfm, app, runtime, spec["expected"][tfm])
    expected_api = spec["pair"].get("integrity", spec["pair"]["version"] != "0.1.1")
    require(runtime["integrity"] == expected_api, "unexpected API")
    if case == "pilot":
        require(len(rows) == 36 and all(r["kind"] == "pilot" for r in rows), "incomplete pilot")
        return runtime, rows
    require(len(rows) == 1 and rows[0]["kind"] == "sample" and rows[0]["work"] == case and
            rows[0]["suite"] == suite and rows[0]["repeat"] == repeat, "sample drift")
    result = rows[0]
    result["startupSeconds"] = launch
    # Successful patch checks have verified the output digest. Keep failure
    # directories untouched, and avoid storing GiB of duplicate runtime files.
    for name in ("input.csp", "output.dll"):
        (scratch / name).unlink(missing_ok=True)
    scratch.rmdir()
    return runtime, result


def qualify(args, lane):
    host = args.hosts / lane
    for tfm in packages.TFMS:
        print("pilot", lane, tfm, flush=True)
        runtime, records = execute(host, tfm, args.corpus, "pilot", host / f"pilot-{tfm}")
        control = args.hosts / "published" / "qualified-net8.0.json"
        if lane != "published" or tfm != "net8.0":
            require(records == json.loads(control.read_bytes())["records"], f"pilot mismatch {lane}/{tfm}")
        write(host / f"qualified-{tfm}.json", {"runtime": runtime, "records": records})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for item in ("hosts", "packs", "feed", "corpus"):
        parser.add_argument("--" + item, type=Path, required=True)
    parser.add_argument("lanes", nargs="+", help="begin with published")
    args = parser.parse_args()
    for name in ("hosts", "packs", "feed", "corpus"):
        setattr(args, name, getattr(args, name).resolve())
    verify_inputs(args.corpus)
    for lane in args.lanes:
        build(args, lane)
        qualify(args, lane)
