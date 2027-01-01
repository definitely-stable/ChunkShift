"""Interleave two warm copies of the REPO-LOC-002 sparse cell on one CPU."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import tempfile

DLL = "ChunkShift.Repository.dll"
WORKER = "ChunkShift.Repository.PackLab.dll"


def overlay(source):
    # Apply only in a disposable worktree. Keep the existing descriptor oracle,
    # key spacing, misses and emitted hit accumulator identical in both processes.
    body = source.read_text()
    i = body.index('            ("stable"')
    j = body.index('        })', i)
    body = body[:i] + '            ("sparse", [127, 79, 1, 257])\n' + body[j:]
    changes = [
        ('64, 4096, size', '64'),
        ('Math.Max(2, 131072 / length)', '256'),
        ('for (int iteration = 0; iteration < 3; ++iteration)',
         'Console.WriteLine("ready");\n                while (Console.ReadLine() == "go")'),
        ('samples.Add(timer.Stop());', 'var cost = timer.Stop();'),
        ('"Replay mismatch.");', '"Replay mismatch.");\n                    '
         'Console.WriteLine(System.Text.Json.JsonSerializer.Serialize(cost));'),
    ]
    for before, after in changes:
        if body.count(before) != 1:
            raise ValueError(before)
        body = body.replace(before, after)
    source.write_text(body)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sample(proc):
    proc.stdin.write("go\n")
    proc.stdin.flush()
    return json.loads(proc.stdout.readline())


def compare(lab, base, candidate, directory):
    result = {"worker": digest(lab / WORKER), "pairs": []}
    tasks = []
    try:
        for lane, library in (("base", base), ("candidate", candidate)):
            path = directory / lane
            shutil.copytree(lab, path)
            shutil.copyfile(library, path / DLL)
            result[lane] = digest(library)
            p = subprocess.Popen(["dotnet", str(path / WORKER), "index-multilayer", str(path / "index")],
                                 text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 env=os.environ | {"DOTNET_PROCESSOR_COUNT": "1", "DOTNET_TieredCompilation": "0"})
            tasks.append(p)
            if p.stdout.readline().strip() != "ready":
                raise ValueError("Worker failed its oracle")
        for i in range(26):
            order = (0, 1) if i % 2 == 0 else (1, 0)
            result["pairs"].append({("base", "candidate")[k]: sample(tasks[k]) for k in order})
        for p in tasks:
            p.stdin.close()
            rows = json.loads(p.stdout.read())
            if p.wait() or rows != result.setdefault("rows", rows):
                raise ValueError("Workers disagree")
        return result
    finally:
        for p in tasks:
            if p.poll() is None:
                p.kill()
                p.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--overlay", type=Path)
    parser.add_argument("--compare", type=Path, nargs=3)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--audit", type=Path)
    args = parser.parse_args()
    if args.overlay:
        overlay(args.overlay)
    else:
        if args.audit:
            data = json.loads(args.audit.read_text())
        else:
            with tempfile.TemporaryDirectory() as tmp:
                data = compare(*args.compare, Path(tmp))
            args.output.write_text(json.dumps(data, indent=2) + "\n")
        if len(data["pairs"]) != 26 or data["rows"][0]["length"] != 64:
            raise ValueError("Wrong workload")
        for field in ("Ms", "CpuMs"):
            for start in (2, 3):
                pairs = data["pairs"][start::2]
                ratios = [p["candidate"][field] / p["base"][field] for p in pairs]
                print(field, start, "wins", sum(r < 1 for r in ratios), "median ratio", statistics.median(ratios),
                      "us", *(statistics.median(p[k][field] for p in pairs) * 1000 / 256
                              for k in ("base", "candidate")))
