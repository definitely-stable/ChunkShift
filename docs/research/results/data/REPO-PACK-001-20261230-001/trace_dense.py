"""Post-hoc Linux I/O counts for the dense control. Never time a traced run."""
import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def require(condition, label):
    if not condition:
        raise ValueError(label)


def output(*argv):
    return subprocess.check_output(argv, text=True).strip()


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def parse(log, paths):
    # The dense worker finishes with Verify in pack order and then
    # Rebuild in reverse order. No repack or ingest runs on this input.
    opened = []
    active = {}
    files = {f"<{path}>": i for i, path in enumerate(paths)}
    with log.open() as stream:
        for line in stream:
            for tag, i in files.items():
                if tag in line:
                    break
            else:
                continue
            if re.search(r"\bopenat2?\(", line):
                if "O_RDONLY" in line and re.search(r" = \d+<", line):
                    active[i] = dict(pack=i, stats=0, pread=0, extents=[])
                    opened.append(active[i])
                continue
            if i not in active:
                continue
            target = active[i]
            if re.search(r"\b(fstat|newfstatat|statx)\(", line):
                target["stats"] += 1
            if "pread64(" not in line:
                continue
            match = re.search(r", (\d+), (\d+)\)\s+= (\d+)\s*$", line)
            require(match is not None, "Unrecognized positional read")
            requested, offset, size = map(int, match.groups())
            # The cache warmer probes EOF on both the warmup and final
            # images. Check the strict Verify/Rebuild totals separately.
            require(requested > 0 and size <= requested, "Unexpected read length")
            target["pread"] += 1
            blocks = target["extents"]
            if blocks and blocks[-1][1:3] == [requested, size] and blocks[-1][0] + size * blocks[-1][3] == offset:
                blocks[-1][3] += 1
            else:
                blocks.append([offset, requested, size, 1])

    order = list(range(len(paths)))
    final = opened[-2 * len(paths):]
    require([entry["pack"] for entry in final] == order + order[::-1], "Missing last opens")
    for entry in final:
        total = paths[entry["pack"]].stat().st_size
        require(all(size > 0 for _, _, size, _ in entry["extents"]), "Unexpected EOF in final opens")
        spans = sorted((o, o + n * size) for o, _, size, n in entry["extents"])
        end = 0
        for start, stop in spans:
            require(start <= end and stop <= total, "Read coverage gap or end beyond file")
            end = max(end, stop)
        require(end == total and sum(n for _, _, _, n in entry["extents"]) == entry["pread"], "Incomplete trace")
    return dict(verify=final[:len(paths)], rebuild=final[len(paths):])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--serial", type=int, required=True)
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()
    require(platform.system() == "Linux" and platform.machine() == "x86_64", "Linux x64 only")
    require(1 <= args.serial <= 999 and not args.out.exists(), "Use a fresh output and serial")
    require(not output("git", "status", "--porcelain"), "Use a clean checkout")
    head = output("git", "rev-parse", "HEAD")
    started = now()
    mode = "smoke" if args.smoke else "full"
    app = "ChunkShift.Repository.PackV1Bench"
    tool = Path("tools/repository-pack-v1-bench")
    worker = tool / "obj/isolated/bin" / app / "release" / (app + ".dll")
    command = ["dotnet", str(worker), mode]
    env = dict(os.environ, DOTNET_TieredCompilation="0")
    run = f"REPO-PACK-001/RUN-{started[:10].replace('-', '')}-{args.serial:03}-{head[:7]}-linux-x64"
    result = dict(run_id=run, head=head, dirty=False, started=started, mode=mode,
                  kind="diagnostic syscall counts only", issues=[144, 145], argv=sys.argv,
                  sdk=output("dotnet", "--version"), python=platform.python_version(),
                  strace=output("strace", "--version").splitlines()[0],
                  script_sha256=sha(Path(__file__)), binary=sha(worker),
                  library=sha(worker.with_name("ChunkShift.Repository.dll")), lanes={})
    with tempfile.TemporaryDirectory() as root:
        prepared = json.loads(subprocess.check_output([*command, "prepare", root, "stress", "-"], env=env))
        inputs = prepared["Workloads"]["Inputs"]
        dense, = [r for r in inputs if r["Name"] == "dense" and r["Suite"] == "blake3"]
        if not args.smoke:
            lock = json.loads((tool / "corpus-lock.json").read_text())["dense"]
            require(dense["Count"] == 65537 and dense["Bytes"] == 524296 and
                    dense["PayloadSha256"] == lock["payload_sha256"] and dense["SequenceSha256"] == lock["blake3"],
                    "Changed dense input")
        result["input"] = dense
        for lane in ("p0", "raw"):
            work = Path(root) / lane
            work.mkdir()
            paths = [work / f"{n}.pack" for n in range(1 if args.smoke else 2)]
            log = work / "reads.log"
            trace = ["strace", "-f", "-qq", "-y", "-s", "0", "-o", str(log),
                     "-e", "trace=openat,openat2,pread64,fstat,newfstatat,statx"]
            for path in paths:
                trace.extend(["-P", str(path)])
            args_path = ["path", root, "dense", "blake3", "32", lane, "forward", str(work)]
            data = json.loads(subprocess.check_output([*trace, *command, *args_path], env=env))
            require(data["Host"]["Engine"] == "jit" and data["Path"]["SourceSha256"] == dense["PayloadSha256"],
                    "Worker source or engine changed")
            written = data["Path"]["Write"]
            require(written["Counts"] == ([512] if args.smoke else [65536, 1]), "Geometry")
            result["host"] = {k: v for k, v in data["Host"].items() if k != "TimestampCost"}
            result["lanes"][lane] = dict(counts=written["Counts"], lengths=[p.stat().st_size for p in paths],
                                         sha256=[sha(p) for p in paths], **parse(log, paths))
    require(head == output("git", "rev-parse", "HEAD") and not output("git", "status", "--porcelain"), "Source changed")
    result["finished"] = now()
    args.out.write_text(json.dumps(result, indent=2) + "\n")
    print(run, sha(args.out))


if __name__ == "__main__":
    main()
