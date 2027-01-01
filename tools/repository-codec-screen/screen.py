"""One small local Fixed24 screen. Requires Python 3.14 and the restored package cache."""
import argparse
from copy import deepcopy
from datetime import datetime, timezone
import gzip
from hashlib import sha256, shake_256
from io import BytesIO
import json
import math
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
LAB = HERE.parent / "repository-pack-lab"
sys.path.insert(0, str(LAB))
from v1_pack_verifier import Descriptor, InvalidPack, Limits, export

ID = "REPO-COMP-004"
BLOCK = 4096
PIN = {
    "assembly": ("zstdsharp.port/0.9.1/lib/net9.0/ZstdSharp.dll",
                 "f996b0635b99fc314354ec7f7e4a3005482a94552ae758efbec86363843a4d4d"),
    "archive": ("blake3/3.1.0/blake3.3.1.0.nupkg",
                "1c112424135c4edf8bb77dea655ac65d60ab0d635b3fd056c778c57b5aafa0d5"),
    "png": ("blake3/3.1.0/logo.png",
            "4ae1ae4353cf10032c93d3f08c5ebd92b6aa939dcec09c56f4bc9383f0648fdb"),
}
FAMILIES = [*PIN, "assets", "pages", "repeated", "random"]
LIMITS = Limits(physical=1 << 20, count=128, index=128 * 60, raw=BLOCK, stored=BLOCK,
                decoded=128 * BLOCK, scratch=2 * BLOCK)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(data):
    return sha256(data).hexdigest()


def source(name):
    if name in PIN:
        base = Path(os.environ.get("NUGET_PACKAGES", Path.home() / ".nuget/packages"))
        relative, pin = PIN[name]
        path = base / relative
        require(0 < path.stat().st_size <= 128 * BLOCK, name)
        raw = path.read_bytes()
        require(digest(raw) == pin, "Package file differs from the frozen input: " + name)
        return raw
    if name == "random":
        return shake_256(b"REPO-COMP-004 random").digest(16 * BLOCK)
    if name == "repeated":
        return (bytes(BLOCK) + b"ABCD" * 1024) * 8
    if name == "pages":
        return b"".join(shake_256(b"page" + bytes([i % 4])).digest(1024)
                        + bytes([i]) + bytes(3071) for i in range(16))
    require(name == "assets", "Unknown input")
    return b"".join(shake_256(b"tile" + bytes([i])).digest(BLOCK if i % 2 else 64)
                    * (1 if i % 2 else 64) for i in range(16))


def replay(directory, suite, cell):
    family, level = cell["family"], cell["level"]
    original = source(family)
    require((directory / "restore.bin").read_bytes() == original * 2, "Wrong restored bytes")
    objects = [original[i:i+BLOCK] for i in range(0, len(original), BLOCK)]
    owners = list(dict.fromkeys(objects))
    raw = b"".join(owners)
    frames, payloads = {}, {}
    for operation in ("source", "copy", "recode"):
        pin = cell["outputs"][operation]
        expected = Descriptor(suite, bytes.fromhex(pin["id"]), bytes.fromhex(pin["digest"]),
                              pin["bytes"], len(owners))
        path = directory / ((pin["id"] if operation == "source" else operation) + ".pack")
        output = BytesIO()
        with path.open("rb") as stream:
            verified = export(stream, output, LIMITS, expected)
            require(output.getvalue() == raw, "Unique bytes or order changed")
            rows = frames[operation] = verified.frames
            for obj, row in zip(owners, rows, strict=True):
                require(len(obj) == row.raw, "Logical boundary moved")
                if row.encoding:
                    require(level and (row.raw-row.stored)*10000 >= (row.raw+60)*500, "Savings")
            stream.seek(64)
            payloads[operation] = stream.read(sum(f.stored for f in rows))
        if operation == "source" and family == "assets" and level:
            # Flip a byte of a compressed payload without modifying the private pack.
            altered = bytearray(path.read_bytes())
            altered[next(f.offset for f in rows if f.encoding)] ^= 1
            try:
                export(BytesIO(altered), BytesIO(), LIMITS)
            except InvalidPack as err:
                require("CRC32C" in str(err), "Wrong rejection")
            else:
                raise ValueError("Changed payload accepted")
    rows = frames["source"]
    require(rows == frames["copy"] and payloads["source"] == payloads["copy"], "Copy bytes changed")
    by_object = dict(zip(owners, rows, strict=True))
    point = rows[cell["point"]["ordinal"]]
    return dict(raw=len(raw), unique=len(rows), stored=len(payloads["source"]),
                compressed=sum(f.encoding for f in rows), occurrences=2*len(objects),
                restoreRead=2*sum(by_object[obj].stored for obj in objects),
                restoreZ=2*sum(by_object[obj].encoding for obj in objects),
                recodeZ=sum(f.encoding for f in frames["recode"]), recodeStored=len(payloads["recode"]),
                point=dict(ordinal=point.ordinal, raw=point.raw, stored=point.stored),
                uniqueSha256=digest(raw), payloadSha256=digest(payloads["source"]))


def check_cell(cell, corpus):
    name, level, ref = cell["family"], cell["level"], cell["oracle"]
    for field in ("raw", "stored", "occurrences", "compressed", "point", "unique"):
        require(cell[field] == ref[field], field)
    n, z, s = cell["unique"], cell["compressed"], cell["stored"]
    m, attempts = 168 + n * 60, n if level else 0
    restored = 2 * corpus[name]["bytes"]
    require(0 < n <= 128 and 0 <= z <= attempts and cell["fallback"] == attempts-z, "Fallback")
    require(cell["restored"] == restored and cell["occurrences"] == 2*math.ceil(restored/(2*BLOCK)),
            "Logical sequence")
    require(name != "random" or z == 0, "Incompressible control")
    require(not level or name != "assets" or 0 < z < n, "Mixed control")
    require(not level or name != "repeated" or n == z == 2, "Dedup control")
    outputs = cell["outputs"]
    require(len({v["id"] for v in outputs.values()}) == 3, "Duplicate PackId")
    require(outputs["source"]["bytes"] == outputs["copy"]["bytes"] == m+s and
            outputs["recode"]["bytes"] == m+ref["recodeStored"], "Physical length")
    stages = {"ingest": (restored, attempts, ref["restoreZ"]+z),
              "open": (m, 0, 0), "verify": (m+s, 0, z), "encode": (ref["raw"], attempts, 0),
              "points": (s, 0, z), "restore": (ref["restoreRead"], 0, ref["restoreZ"]),
              "copy": (s, 0, 0), "copyVerify": (m+s, 0, z),
              "recode": (s, attempts, z), "recodeVerify": (m+ref["recodeStored"], 0, ref["recodeZ"])}
    require(stages.keys() == cell["times"].keys(), "Phase set")
    for stage, expected in stages.items():
        data = cell["times"][stage]
        require((data["read"], data["enc"], data["dec"]) == expected, f"{name}/{level}/{stage} ledger")
        require(all(math.isfinite(data[x]) and data[x] >= 0 for x in ("us", "cpuUs", "alloc")), "Timing")


def check(record):
    pins = record["sources"]
    require(digest(json.dumps(pins, sort_keys=True).encode()) == record["definitionSha256"], "Definition")
    corpus = record["inputs"]
    require(set(corpus) == set(FAMILIES) and all(corpus[k]["sha256"] == p for k, (_, p) in PIN.items()),
            "Corpus pin")
    for name in FAMILIES:
        if name not in PIN:
            raw = source(name)
            require(corpus[name] == dict(bytes=len(raw), sha256=digest(raw)), "Proxy input pin")
    require([w["suite"] for w in record["workers"]] == [1, 2], "Suite order")
    logical = {}
    for worker in record["workers"]:
        blake = worker["suite"] == 1
        require(worker["peak"] > 0 and worker["crc"] in ("sse42-x64", "sse42", "arm64-crc", "arm-crc", "portable"),
                "Runtime")
        require([t["level"] for t in worker["thresholds"]] == [1, 3] and
                all(t["bps"] == 5*(1940-t["stored"]) > 0 for t in worker["thresholds"]), "Threshold")
        policy = [0, 1, 3]
        require(len(worker["cells"]) == 21, "Incomplete screen")
        for i, cell in enumerate(worker["cells"]):
            name = cell["family"]
            require(name == FAMILIES[i//3] and cell["level"] == policy[((i%3 if blake else 2-i%3) + i//3)%3]
                    and cell["copyFirst"] == ((i%2 == 0) == blake), "Launch order")
            check_cell(cell, corpus)
            identity = (cell["unique"], cell["raw"], cell["oracle"]["uniqueSha256"])
            require(logical.setdefault(name, identity) == identity, "Logical disagreement")
    for field in ("copy", "verify", "ingest"):
        bad = deepcopy(record["workers"][0]["cells"][0])
        bad["times"][field]["dec"] += 1
        try:
            check_cell(bad, corpus)
        except ValueError:
            continue
        raise ValueError("Changed codec counter accepted")
    print(record["runId"], "42 cells, 126 pack proofs, 4 threshold pairs and all controls passed.")


def check_host(record, host):
    os_id = {"Linux": "linux", "Windows": "win"}[host["os"]]
    arch = host["arch"].lower()
    require(arch in ("x64", "arm64") and host["githubRun"].isdecimal(), "Runner")
    day = datetime.fromisoformat(record["startUtc"]).strftime("%Y%m%d")
    expected = (f"{ID}/RUN-{day}-{host['attempt']:03d}-{host['commit'][:7]}-"
                f"{os_id}-{arch}-gh{host['githubRun']}")
    require(record["experiment"] == host["experiment"] == ID and host["issue"] == 138
            and record["runId"] == expected and record["commit"] == host["commit"]
            and record["dirty"] is False, "Checkout or RunId")
    require(host["protocol"] == record["sources"]["tools/repository-codec-screen/PROTOCOL.md"],
            "Protocol revision")
    require(host["sdk"] == record["sdk"] and host["sdk"].startswith("11.")
            and host["python"] == "Python " + record["python"].split()[0]
            and record["python"].startswith("3.14."), "Toolchain")
    require(all(w["arch"].lower() == arch and w["runtime"].startswith(".NET 10.")
                for w in record["workers"]), "Worker runtime or architecture")


def capture(dll, number, host):
    def command(*args):
        return subprocess.check_output(args, cwd=ROOT, text=True).strip()

    start = datetime.now(timezone.utc)
    commit = command("git", "rev-parse", "HEAD")
    arch = platform.machine().lower()
    platform_id = ("win" if os.name == "nt" else "linux") + "-" + {
        "amd64": "x64", "x86_64": "x64", "aarch64": "arm64"}.get(arch, arch)
    run = f"{ID}/RUN-{start:%Y%m%d}-{number:03d}-{commit[:7]}-{platform_id}"
    if host is not None:
        run += "-gh" + host["githubRun"]
    print(run, flush=True)
    files = [HERE / p for p in ("Program.cs", "ChunkShift.Repository.CodecScreen.csproj", "screen.py", "PROTOCOL.md")]
    files += [LAB / "v1_pack_verifier.py", LAB / "v1_zstd_window.py", HERE.parent / "csm-fixtures/blake3_reference.py",
              ROOT / "Directory.Packages.props"]
    if host is not None:
        files.append(ROOT / ".github/workflows/repository-codec-screen.yml")
    pins = {p.relative_to(ROOT).as_posix(): digest(p.read_bytes()) for p in files}
    cpu = platform.processor() or os.environ.get("PROCESSOR_IDENTIFIER", "unknown")
    if Path("/proc/cpuinfo").exists():
        cpu = next((line.split(":")[-1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                    if line.startswith("model name")), cpu)
    record = dict(experiment=ID, issues=[138, 10, 144], runId=run, commit=commit, startUtc=start.isoformat(),
                  dirty=bool(command("git", "status", "--porcelain")), sources=pins,
                  definitionSha256=digest(json.dumps(pins, sort_keys=True).encode()),
                  binaries={p.name: digest(p.read_bytes()) for p in sorted(dll.parent.glob("*.dll"))},
                  os=platform.platform(), cpu=cpu, python=sys.version, sdk=command("dotnet", "--version"),
                  affinity=sorted(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else None,
                  mode="Release JIT, 1 warm-up + 21 observations per suite, tiering off",
                  packages={"ZstdSharp.Port": "0.9.1", "Blake3": "3.1.0"},
                  command="python -B tools/repository-codec-screen/screen.py <Release DLL> <output> " +
                          ("--host host.json" if host is not None else f"--number {number}"),
                  inputs={}, workers=[])
    for suite in (1, 2):
        with tempfile.TemporaryDirectory() as work:
            for name in FAMILIES:
                raw = source(name)
                (Path(work) / (name+".bin")).write_bytes(raw)
                record["inputs"][name] = dict(bytes=len(raw), sha256=digest(raw))
            worker = json.loads(subprocess.check_output(["dotnet", dll, work, str(suite)], timeout=60,
                                env=dict(os.environ, DOTNET_TieredCompilation="0", DOTNET_PROCESSOR_COUNT="2")))
            print(f"Suite {suite}: worker complete, replaying private packs.", flush=True)
            for cell in worker["cells"]:
                path = Path(work) / f"{cell['family']}-{cell['level']}"
                cell["oracle"] = replay(path, suite, cell)
                check_cell(cell, record["inputs"])
            record["workers"].append(worker)
    record["endUtc"] = datetime.now(timezone.utc).isoformat()
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dll", type=Path, nargs="?")
    parser.add_argument("output", type=Path)
    run = parser.add_mutually_exclusive_group()
    run.add_argument("--number", type=int)
    run.add_argument("--host", type=Path, help="Hosted CI run identity and toolchain")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    host = json.loads(args.host.read_bytes()) if args.host else None
    if args.check:
        record = json.loads(gzip.decompress(args.output.read_bytes()))
    else:
        number = host["attempt"] if host is not None else args.number
        require(args.dll and args.dll.is_file() and number and 1 <= number <= 999 and not args.output.exists(),
                "Provide the Release DLL, a new output file and --number 1..999 or --host")
        record = capture(args.dll.resolve(), number, host)
    if host is not None:
        check_host(record, host)
    check(record)
    if not args.check:
        with args.output.open("xb") as target:
            target.write(gzip.compress((json.dumps(record, sort_keys=True)+"\n").encode(), mtime=0))


if __name__ == "__main__":
    main()
