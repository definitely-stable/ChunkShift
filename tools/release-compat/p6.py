#!/usr/bin/env python3
"""Exercise buffered write failure during PendingFile disposal in a Linux child."""
import argparse
import json
from pathlib import Path
import re
import select
import signal
import subprocess
import sys

from inputs import controls
from packages import REPO, SOURCE, build, require, sha, write

# Both caps exceed the 15-byte destination sentinel. Even the smallest
# registered-profile mismatch buffers 200 bytes before disposal.
LIMITS = (64, 191)


def ignore_file_signal():
    # Keep SIGXFSZ local to the child. Failed writes then return EFBIG.
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)


def run_child(root, binary, assembly, cap):
    import resource

    work = root / f"cases-{cap}"
    work.mkdir()
    args = ["dotnet", str(binary), str(root / "controls"), str(work)]
    with (root / "commands.jsonl").open("a", encoding="utf-8") as commands:
        print(json.dumps(args), file=commands)
    log = root / f"apply-{cap}.jsonl"
    with log.open("x", encoding="utf-8") as raw, subprocess.Popen(
            args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            preexec_fn=ignore_file_signal, text=True) as proc:
        try:
            require(select.select([proc.stdout], [], [], 120)[0], "no warm-up result")
            line = proc.stdout.readline()
            raw.write(line)
            ready = json.loads(line)
            require(ready["kind"] == "ready" and ready["sha256"] == assembly and
                    Path(ready["path"]) == binary.with_name("ChunkShift.Patching.dll"),
                    f"unexpected Patching assembly: {ready}")
            resource.prlimit(proc.pid, resource.RLIMIT_FSIZE, (cap, cap))
            require(resource.prlimit(proc.pid, resource.RLIMIT_FSIZE) == (cap, cap), "wrong file limit")
            output, _ = proc.communicate("go\n", timeout=120)
            raw.write(output)
        except BaseException:
            proc.kill()
            raw.write(proc.communicate()[0] or "")
            raise
    rows = [json.loads(line) for line in output.splitlines()]
    return check(rows, cap, work, proc.returncode, sha(log))


def check(rows, cap, work, exit_code, digest):
    names = {f"{suite}-{source}-{case}"
             for suite in ("base-a", "base-a-blake3")
             for source in ("base", "payload", "both")
             for case in ("valid", "length")}
    names.update(("chunkshift.sha256.v1-recut", "chunkshift.blake3-256.v1-recut"))
    expected = {(name, exists) for name in names for exists in (False, True)}
    observed = {(row["name"], row["exists"]) for row in rows}
    require(len(rows) == len(expected) and observed == expected, "incomplete P6 matrix")
    leaks = []
    for row in rows:
        require(row["kind"] == "apply" and row["duringDispose"] and row["owns"] and row["original"],
                f"missing EFBIG during disposal, lost stream or changed destination: {row}")
        directory = work / f"{row['name']}-{row['exists']}"
        target = directory / "destination.bin"
        require(target.read_bytes() == b"existing output" if row["exists"] else not target.exists(),
                f"unexpected destination: {target}")
        remaining = [p for p in directory.iterdir() if p != target]
        require(bool(remaining) != row["passed"] and len(remaining) == len(row["remaining"]),
                f"post-exit contents differ: {directory}")
        if remaining:
            file, = remaining
            info, = row["remaining"]
            require(file == Path(info["file"]) and file.suffix == ".tmp" and
                    file.stat().st_size == info["size"] == cap and sha(file) == info["sha256"],
                    f"unexpected residue: {directory}")
            leaks.append(row)
    require(exit_code == int(bool(leaks)), "child status disagrees with observed residue")
    return dict(cap=cap, cases=len(rows), duringDispose=len(rows), leaks=len(leaks),
                d13Leaks=sum(r["name"].endswith("-recut") for r in leaks), sha256=digest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="fresh private evidence directory")
    parser.add_argument("--feed", type=Path, required=True, help="flat nuget.org mirror")
    parser.add_argument("--candidate-feed", type=Path)
    parser.add_argument("--candidate-version")
    parser.add_argument("--blake3", choices=["3.0.2", "3.1.0"], default="3.1.0")
    parser.add_argument("--zstd", choices=["0.8.8", "0.9.1"], default="0.8.8")
    parser.add_argument("--expect-leak", action="store_true", help="require the old failure in all cases")
    args = parser.parse_args()
    require(sys.platform == "linux", "the prlimit probe needs Linux")
    pair = (args.feed, "0.1.1", "3.0.2", "0.8.8")
    if args.candidate_feed or args.candidate_version:
        require(args.candidate_feed and args.candidate_version != "0.1.1" and
                re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]*", args.candidate_version or ""),
                "provide both a candidate feed and a distinct candidate version")
        pair = (args.candidate_feed, args.candidate_version, args.blake3, args.zstd)

    root = args.out.resolve()
    root.mkdir(parents=True)
    controls(root / "controls")
    write(root / "inputs.json", {p.name: sha(p) for p in (root / "controls").iterdir()})
    program = SOURCE / "p6/Program.cs"
    write(root / "launch.json", {
        "command": sys.argv, "python": sys.version, "limits": LIMITS,
        "source": {p.name: sha(p) for p in (Path(__file__), program, SOURCE / "Consumer.csproj")},
        "commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO, text=True).strip(),
        "dirty": bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=REPO)),
    })
    expected = build(root, args.feed, *pair, sources=(program,))
    binary = root / "app/bin/Release/net10.0/Consumer.dll"
    results = [run_child(root, binary, expected["net10.0"]["ChunkShift.Patching"], limit)
               for limit in LIMITS]
    passed = all(row["leaks"] == (row["cases"] if args.expect_leak else 0) for row in results)
    write(root / "results.json", dict(expectLeak=args.expect_leak, passed=passed, limits=results))
    print(f"Observed {sum(row['leaks'] for row in results)} leaks in {sum(row['cases'] for row in results)} cases")
    require(passed, "expected a leak in every case" if args.expect_leak else "temporary files remain")


if __name__ == "__main__":
    main()
