"""Run smoke, cross-version consumption and one optional paired experiment."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from hosts import HERE, REPO, require, sha, write
from pack import delta


def run(args):
    out = args.out.resolve()
    out.mkdir(parents=True)
    require(subprocess.check_output(["dotnet", "--version"], text=True).strip() == "10.0.204",
            "install the pinned SDK in a private DOTNET_ROOT")
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO, text=True).strip()
    require(not subprocess.check_output(["git", "status", "--porcelain"], cwd=REPO), "dirty source tree")
    feed = out / "feed"
    corpus = out / "corpus"
    hosts = out / "hosts"
    pack = out / "packs/selected"
    evidence = out / "evidence"
    evidence.mkdir()
    harness = REPO / "tools/release-compat"

    def invoke(script, *arguments):
        cmd = [sys.executable, "-B", str(script), *map(str, arguments)]
        with (evidence / "commands.jsonl").open("a", encoding="utf-8") as commands:
            print(json.dumps(cmd), file=commands)
        print(*cmd, flush=True)
        subprocess.run(cmd, check=True, cwd=REPO)

    source = ["--mirror", args.mirror] if args.mirror else ["--nuget"]
    invoke(HERE / "feed.py", "--out", feed, *source)
    invoke(HERE / "corpus.py", "--root", corpus, "--runtime-feed", feed)
    method = ["--" + flag for flag in ("integrity", "dispatch") if flag in args.scope]
    invoke(HERE / "compose.py", "--out", pack, "--feed", feed, "--revision", commit,
           "--batch", args.batch, *method)
    info = json.loads((pack / "pair.json").read_bytes())
    common = ["--feed", feed, "--candidate-feed", pack / "feed", "--candidate-version",
              info["version"], "--blake3", info["blake"], "--zstd", info["zstd"]]
    lanes = ["published", "selected"]
    if args.mode == "dispatch":
        scalar = pack.parent / "scalar"
        invoke(HERE / "compose.py", "--out", scalar, "--feed", feed, "--revision", commit,
               "--batch", args.batch + "s")
        before, after = [json.loads((d / "sources.json").read_bytes())["outputs"] for d in (scalar, pack)]
        changed = delta(before, after)
        require(set(changed) == {f"src/ChunkShift/Chunking/{name}.cs"
                                 for name in ("ChunkBoundaryState", "FastCdcGearTable", "FastCdcAvx2")},
                "unexpected source difference in scanner confirmation")
        write(evidence / "dispatch.json", changed)
        lanes.append("scalar")
    invoke(HERE / "hosts.py", "--hosts", hosts, "--packs", pack.parent, "--feed", feed,
           "--corpus", corpus, *lanes)
    if args.mode == "contract":
        native = ["--online-compiler"] if not args.compiler_feed else []
        invoke(HERE / "smoke.py", "--pack", pack, "--out", out / "smoke", "--feed",
               args.compiler_feed or feed, "--rid", args.rid, *native)
        invoke(harness / "run.py", "--out", out / "cross", *common, "--runtime-pair")
        if args.rid.startswith("linux-"):
            invoke(harness / "p6.py", "--feed", feed, "--out", out / "p6-before", "--expect-leak")
            invoke(harness / "p6.py", *common, "--out", out / "p6-after")
        portable = json.loads((out / "smoke/portable.json").read_bytes())
        portable["manifestDigests"] = json.loads((out / "cross/candidate/net10.0-csm.json").read_bytes())
        portable["checks"] = json.loads((out / "cross/results.json").read_bytes())
        require(len(portable["manifestDigests"]) == 48 and len(portable["checks"]) == 12, "missing controls")
        # Windows and Linux must write the same line endings for byte comparison.
        (evidence / "portable.json").write_bytes(
            (json.dumps(portable, sort_keys=True, indent=2) + "\n").encode("utf-8"))
    else:
        invoke(HERE / "collect.py", "--hosts", hosts, "--corpus", corpus,
               "--out", out / "paired", "--group", args.mode, "--selected", "selected",
               "--number", args.number, "--tfm", args.tfm)
        invoke(HERE / "evaluate.py", out / "paired")

    for tfm in ("net8.0", "net10.0"):
        runtime = json.loads((hosts / "selected" / f"qualified-{tfm}.json").read_bytes())["runtime"]
        require(runtime["rid"] == args.rid, f"unexpected runtime: {runtime}")
    write(evidence / "run.json", dict(commit=commit, pair=info, rid=args.rid, mode=args.mode,
                                      sources=sha(pack / "sources.json"), scope=args.scope,
                                      corpus=sha(corpus / "inputs.json")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--mirror", type=Path)
    parser.add_argument("--compiler-feed", type=Path)
    parser.add_argument("--rid", required=True, choices=["linux-x64", "linux-arm64", "win-x64"])
    parser.add_argument("--scope", required=True,
                        choices=["cleanup", "dispatch", "integrity", "dispatch-integrity"])
    parser.add_argument("--mode", required=True, choices=["contract", "pair", "patch", "verify", "dispatch"])
    parser.add_argument("--tfm", choices=["net8.0", "net10.0"], default="net10.0")
    parser.add_argument("--batch", required=True)
    parser.add_argument("--number", type=int)
    args = parser.parse_args()
    if args.mode == "verify" and "integrity" not in args.scope:
        parser.error("verification needs the extra API")
    if args.mode == "dispatch" and args.scope != "dispatch":
        parser.error("dispatch confirmation isolates the scanner change in Core")
    if args.mode == "patch" and args.tfm != "net10.0":
        parser.error("Patching requires net10.0")
    if args.mode != "contract" and (args.number is None or not 1 <= args.number <= 999):
        parser.error("choose a new run number")
    run(args)
