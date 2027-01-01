"""REPO-INGEST-006. Capture one Linux cell, keeping every process and quiescent inventory."""

import argparse
from compression import zstd
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import select
import shutil
import subprocess
import sys
import time

LAB = Path(__file__).resolve().parent
REPO = LAB.parents[1]
BIN = LAB / "bin/Release/net10.0"
DLL = BIN / "ChunkShift.Repository.PackLab.dll"
EXPERIMENT = "REPO-INGEST-006"
ORACLE = LAB.with_name("repository-pack-lab")
sys.path.insert(0, str(ORACLE))
from v1_repository_process import _read_ref
from v1_scale import require


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def metadata(args):
    def command(*cmd):
        return subprocess.check_output(cmd, cwd=REPO, text=True, timeout=15).strip()

    require(platform.system() == "Linux" and platform.machine() == "x86_64", "Linux x64 only")
    require(not command("git", "status", "--porcelain"), "Capture from a clean checkout")
    commit = command("git", "rev-parse", "HEAD")
    sources = (list(LAB.glob("*.py")) + list(LAB.glob("*.cs*")) + [LAB / "README.md", LAB / "RUN.md"] +
               [Path(module.__file__).resolve() for module in list(sys.modules.values())
                if getattr(module, "__file__", None) and Path(module.__file__).resolve().is_relative_to(REPO / "tools")
                and module.__name__ != "__main__"])
    pins = {str(p.relative_to(REPO)): digest(p) for p in sorted(set(sources))}
    files = [p for p in BIN.rglob("*") if p.is_file() and
             (p.parent == BIN or p.parent == BIN / "runtimes/linux-x64/native")]
    cpu = next(s.split(":", 1)[1].strip() for s in Path("/proc/cpuinfo").read_text().splitlines()
               if s.startswith("model name"))
    start = datetime.now(timezone.utc)
    return dict(experiment=EXPERIMENT, issues=[133, 10, 11], startedUtc=start.isoformat(),
                runId=f"{EXPERIMENT}/RUN-{start:%Y%m%d}-{args.sequence:03}-{commit[:7]}-linux-x64",
                commit=commit, dirty=False, sources=pins,
                definitionSha256=sha256(json.dumps(pins, sort_keys=True).encode()).hexdigest(),
                binaries={str(p.relative_to(BIN)): digest(p) for p in sorted(files)},
                sdk=command("dotnet", "--version"),
                packages=sorted(json.loads(DLL.with_suffix(".deps.json").read_text())["libraries"]),
                python=platform.python_version(), libzstd=zstd.zstd_version, host=platform.platform(), cpu=cpu,
                limits={p.name: p.read_text().strip() for p in Path("/sys/fs/cgroup").glob("*.max")
                        if p.name in ("cpu.max", "memory.max")},
                engine="net10.0 Release JIT", cpuSet=sorted(os.sched_getaffinity(0)),
                dotnetCpuCount=os.environ["DOTNET_PROCESSOR_COUNT"], tiered=os.getenv("DOTNET_TieredCompilation"),
                argv=["python3.14", "-B", str(LAB.relative_to(REPO) / "capture.py"), *sys.argv[1:-1], "OUT"],
                writers=args.writers, overlap=args.overlap, reverse=args.order == "reverse",
                suite="sha" if (args.writers, args.overlap) in ((2, 50), (4, 100)) else "blake")


def sample(root, sequence):
    return dict(files={str(p.relative_to(root)): p.stat().st_size for p in sorted(root.rglob("*")) if p.is_file()},
                journals=sorted(p.name for p in root.glob("ingest-*")), head=_read_ref(root, sequence))


def capture(out, data):
    n, overlap = data["writers"], data["overlap"]
    order = list(reversed(range(n))) if data["reverse"] else list(range(n))
    root = out / "store"
    processes = []
    data["snapshots"] = snapshots = {}
    data["workers"] = workers = []
    start = time.monotonic()

    def remaining():
        seconds = 60 - (time.monotonic() - start)
        if seconds <= 0:
            raise TimeoutError("Cell exceeded 60 seconds")
        return seconds

    def launch(role, index=0):
        with (out / f"{role}{index}.stderr").open("xb") as err:
            proc = subprocess.Popen(["dotnet", DLL, role, root, data["suite"], str(overlap), str(index)],
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=err, text=True)
        processes.append(proc)
        return proc

    def line(proc, gate=None):
        require(select.select([proc.stdout], [], [], remaining())[0], f"Timeout waiting for {gate}")
        raw = proc.stdout.readline()
        require(raw, f"Unexpected process exit at {gate}")
        obj = json.loads(raw)
        if gate:
            require(obj == {"gate": gate}, f"Expected gate {gate}")
        else:
            require(proc.wait(timeout=remaining()) == 0 and not proc.stdout.read(), "Worker did not finish cleanly")
            require(obj["pid"] == proc.pid and "outcome" in obj, "Unexpected worker identity or output")
            return obj

    def go(proc):
        proc.stdin.write("go\n")
        proc.stdin.flush()

    try:
        seed = launch("seed")
        line(seed, "seeded")
        snapshots["seed"] = sample(root, 1)
        writers = [launch("writer", i) for i in range(n)]
        for gate in ("intent1", "intent2", "staged"):
            for proc in writers:
                line(proc, gate)
            snapshots[gate] = sample(root, 1)
            if gate != "staged":
                for proc in writers:
                    go(proc)
        go(seed)
        line(seed, "pinned")
        require(sample(root, 1) == snapshots["staged"], "Writer fence altered the store")
        sequence = 1
        for rank, i in enumerate(order):
            proc = writers[i]
            go(proc)
            if rank and overlap == 50:
                line(proc, "intent3")
                snapshots[f"retry{i}"] = sample(root, sequence)
                go(proc)
            workers.append(dict(writer=i, **line(proc)))
            sequence += int(not rank or overlap == 50)
            snapshots[f"done{i}"] = sample(root, sequence)
        go(seed)
        data["seed"] = line(seed)
        snapshots["before"] = sample(root, sequence)
        require(snapshots["before"] == snapshots[f"done{order[-1]}"], "Reader fence altered the store")

        archive = out / "installed"
        archive.mkdir()
        for path in root.glob("*.pack"):
            shutil.copyfile(path, archive / path.name)
        data["cut"] = line(launch("cut"))
        snapshots["interrupted"] = sample(root, sequence)
        recover = launch("recover")
        line(recover, "clean")
        snapshots["clean"] = sample(root, sequence)
        go(recover)
        data["recover"] = line(recover)
        snapshots["rebuilt"] = sample(root, sequence + 1)
        require(all(p.stat().st_size == 0 for p in out.glob("*.stderr")), "Unexpected worker stderr")
        remaining()
    finally:
        for proc in processes:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            proc.stdin.close()
            proc.stdout.close()
        data["captureUs"] = round((time.monotonic() - start) * 1_000_000)
        data["finishedUtc"] = datetime.now(timezone.utc).isoformat()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("writers", type=int, choices=(2, 4))
    parser.add_argument("overlap", type=int, choices=(50, 100))
    parser.add_argument("order", choices=("forward", "reverse"))
    parser.add_argument("sequence", type=int)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    out = args.output.resolve()
    require(not out.is_relative_to(REPO) and 1 <= args.sequence <= 999, "Fresh external output and RunId required")
    data = metadata(args)
    out.mkdir()
    try:
        capture(out, data)
        data["capture"] = "COMPLETE"
    except Exception as error:
        data["capture"] = f"{type(error).__name__}: {error}"
        raise
    finally:
        (out / "capture.json").write_text(json.dumps(data, indent=2) + "\n")
    print(data["runId"], "captured", data["captureUs"], "us")
