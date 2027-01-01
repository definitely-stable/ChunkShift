"""Short Linux x64 JIT run for #144. Use a fresh output directory outside Git."""

import argparse
from compression import zstd
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import platform
import subprocess
import sys
import os

from v1_scale_oracle import project

LAB = Path(__file__).resolve().parent
REPO = LAB.parents[1]
BIN = LAB / "bin/Release/net10.0"
DLL = BIN / "ChunkShift.Repository.PackLab.dll"

# Expected packs, physical locations, additional zstd copies.
PROFILES = {
    "single": (1, 65_536, 0), "middle": (64, 65_536, 0), "many": (1024, 65_536, 0),
    "blake": (16, 4000, 400), "mixed": (128, 64_000, 6400),
    "ceiling": (1024, 1_000_000, 0),
}


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def command(*args):
    return subprocess.check_output(args, cwd=REPO, text=True).strip()


def launch(*args):
    return json.loads(subprocess.check_output(
        ["dotnet", DLL, *args], cwd=REPO, text=True,
        env={**os.environ, "DOTNET_TieredCompilation": "0"}))


def fingerprint(path):
    return sha256(path.read_bytes()).hexdigest()


def metadata(experiment, sequence, issues, sources):
    start = datetime.now(timezone.utc)
    require(platform.system() == "Linux" and platform.machine() == "x86_64", "Linux x64 lab only")
    commit = command("git", "rev-parse", "HEAD")
    definition = {name: fingerprint(LAB / name) for name in sorted(sources)}
    cpu = next(s.split(":", 1)[1].strip() for s in Path("/proc/cpuinfo").read_text().splitlines()
               if s.startswith("model name"))
    cgroup = Path("/sys/fs/cgroup")
    return dict(
        experiment=experiment, issues=issues, startedUtc=start.isoformat(),
        runId=f"{experiment}/RUN-{start:%Y%m%d}-{sequence}-{commit[:7]}-linux-x64",
        commit=commit, dirty=bool(command("git", "status", "--porcelain")),
        definitionSha256=sha256(json.dumps(definition, sort_keys=True).encode()).hexdigest(),
        sourceSha256=definition,
        binariesSha256={p.name: fingerprint(p) for p in sorted(BIN.glob("*.dll"))},
        sdk=command("dotnet", "--version"), runtimes=command("dotnet", "--list-runtimes").splitlines(),
        packages=sorted(json.loads(DLL.with_suffix(".deps.json").read_text())["libraries"]),
        python=platform.python_version(), libzstd=zstd.zstd_version, host=platform.platform(), cpu=cpu,
        limits={p.name: p.read_text().strip() for p in (cgroup / "cpu.max", cgroup / "memory.max")
                if p.exists()},
        engine="Release JIT, DOTNET_TieredCompilation=0", argv=sys.argv, raw="results.json")


def validate_projection(profile, observed):
    packs, count, copies = PROFILES[profile]
    expected = ((count - 2 * copies) * 8 + 2 * copies * 1024)
    require((observed["packs"], observed["locations"], observed["zstdFrames"], observed["decodedBytes"])
            == (packs, count, copies, expected), f"{profile} geometry")
    require(len(bytes.fromhex(observed["mapSha256"])) == 32, f"{profile} digest")
    require(observed["physicalBytes"] >= packs * 168 + count * 60, f"{profile} geometry")


def audit(data):
    names = list(PROFILES)
    require([s["profile"] for s in data["samples"]] == names + names[::-1], "incomplete order")
    require(data["guards"] == {"rejected": 2}, "limits")
    for s in data["samples"]:
        name = s["profile"]
        validate_projection(name, s["observed"])
        require(s["observed"] == data["oracle"][name], f"{name} rebuild diverged from Python")
        require(s["indexBytes"] == 60 * PROFILES[name][1], "index size")
        require(s["after"]["peak"] >= s["before"]["peak"] > 0, "peak RSS")
        require(s["elapsedMs"] > 0 and s["allocated"] > 0 and s["cpuMs"] >= 0, "counters")
        require(s["frameStride"] > 0 and s["locationStride"] == s["frameStride"] + 32, "strides")


def run(root):
    root.mkdir(parents=True, exist_ok=False)
    data = metadata("REPO-PACK-001", "010", [144], [
        "V1Scale.cs", "v1_scale.py", "v1_scale_oracle.py", "v1_pack_verifier.py", "v1_zstd_window.py",
        "../csm-fixtures/blake3_reference.py", "V1-SCALE.md", "Program.cs"])
    data.update(oracle={}, samples=[])
    for name, (packs, count, _) in PROFILES.items():
        path = root / name
        require(launch("v1-scale", "prepare", name, path) == dict(packs=packs, locations=count), name)
        data["oracle"][name] = project(path, packs)
        validate_projection(name, data["oracle"][name])
        print(name, "verified", flush=True)

    for name in [*PROFILES, *reversed(PROFILES)]:
        row = launch("v1-scale", "measure", name, root / name)
        require(row["observed"] == data["oracle"][name], name)
        data["samples"].append(dict(profile=name, **row))
        print(f'{name} {row["elapsedMs"]:.1f} ms  peak {row["after"]["peak"] / 2**20:.1f} MiB', flush=True)
    data["guards"] = launch("v1-scale", "limits", "many", root / "many")
    audit(data)
    data["finishedUtc"] = datetime.now(timezone.utc).isoformat()
    (root / "results.json").write_text(json.dumps(data, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--audit", action="store_true", help="check the saved run without regenerating")
    args = parser.parse_args()
    if args.audit:
        audit(json.loads((args.directory / "results.json").read_text()))
    else:
        run(args.directory.resolve())
    print("scale checks passed")
