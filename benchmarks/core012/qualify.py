"""Run smoke, cross-version consumption and one optional paired experiment."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import sequence
from hosts import HERE, REPO, require, sha, write
from pack import ENCODERS, WRITER, delta


def read(path):
    return json.loads(path.read_bytes())


def check_contract(checks):
    expected = {}
    for producer in ("baseline", "candidate"):
        for consumer in ("baseline", "candidate", "old-client"):
            key = producer + "-to-" + consumer + "/"
            expected[key + "net8.0"] = dict(scan=24, manifest=48)
            expected[key + "net10.0"] = dict(scan=24, manifest=48, plan=4, apply=112)
    require(checks == expected, "incomplete TFM, direction or coverage")


def check_archives(graph, pair):
    version = pair["version"]
    for name in ("ChunkShift", "ChunkShift.Patching"):
        require(graph[name + "/" + version] == pair["packages"][name]["sha256"], "package substitution")


def check_scope(pair, source, commit, scope, writer="a"):
    settings = dict(blake="3.0.2", zstd="0.8.8", cleanup=True, clearing="none",
                    io=False, dispatch="dispatch" in scope, integrity="integrity" in scope)
    if scope == sequence.SCOPE:
        settings["sequential"] = True
        require(all(source.get("outputs", {}).get(name) == after for name, (_, after) in sequence.PRODUCT.items()),
                "unexpected sequential source")
    if writer != "a":
        require(scope == "cleanup" and writer in ("b", "c"), "unexpected writer comparison")
        settings["writer"] = writer
    require(pair["revision"] == source["base"] == commit, "wrong package revision")
    require(settings == source["settings"] and settings.items() <= pair.items()
            and pair.get("writer", "a") == writer
            and pair.get("sequential", False) == settings.get("sequential", False),
            "unexpected reduction for requested scope")


def logical_digest(path):
    # Compare ordered full observations, excluding the host-specific runtime record.
    rows = [json.loads(row) for row in path.read_bytes().splitlines()]
    logical = [r for r in rows if r["kind"] != "runtime"]
    require(len(logical) == 24 + 48 + 4 + 112, "missing cross-version observations")
    return hashlib.sha256(json.dumps(logical, sort_keys=True).encode()).hexdigest()


def run(args):
    out = args.out.resolve()
    out.mkdir(parents=True)
    require(subprocess.check_output(["dotnet", "--version"], text=True).strip() == "10.0.405",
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
    method = ["--" + flag for flag in ("integrity", "dispatch", "sequential") if flag in args.scope]
    invoke(HERE / "compose.py", "--out", pack, "--feed", feed, "--revision", commit,
           "--batch", args.batch, *method)
    info = json.loads((pack / "pair.json").read_bytes())
    check_scope(info, read(pack / "sources.json"), commit, args.scope)
    common = ["--feed", feed, "--candidate-feed", pack / "feed", "--candidate-version",
              info["version"], "--blake3", info["blake"], "--zstd", info["zstd"]]
    lanes = ["published", "selected"]
    if args.mode == "dispatch":
        scalar = pack.parent / "scalar"
        invoke(HERE / "compose.py", "--out", scalar, "--feed", feed, "--revision", commit,
               "--batch", args.batch + "s")
        check_scope(read(scalar / "pair.json"), read(scalar / "sources.json"), commit, "cleanup")
        before, after = [json.loads((d / "sources.json").read_bytes())["outputs"] for d in (scalar, pack)]
        changed = delta(before, after)
        require(set(changed) == {f"src/ChunkShift/Chunking/{name}.cs"
                                 for name in ("ChunkBoundaryState", "FastCdcGearTable", "FastCdcAvx2")},
                "unexpected source difference in scanner confirmation")
        write(evidence / "dispatch.json", changed)
        lanes.append("scalar")
    if args.mode == "encoder":
        control = read(pack / "sources.json")["outputs"]
        for lane in ("b", "c"):
            variant = pack.parent / lane
            invoke(HERE / "compose.py", "--out", variant, "--feed", feed, "--revision", commit,
                   "--batch", args.batch + lane, "--writer", lane)
            source = read(variant / "sources.json")
            check_scope(read(variant / "pair.json"), source, commit, args.scope, lane)
            require(delta(control, source["outputs"]) == {WRITER: [ENCODERS["a"], ENCODERS[lane]]},
                    "unisolated writer change")
            lanes.append(lane)
    invoke(HERE / "hosts.py", "--hosts", hosts, "--packs", pack.parent, "--feed", feed,
           "--corpus", corpus, *lanes)
    native = ["--compiler-feed", args.compiler_feed] if args.compiler_feed else ["--online-compiler"]
    invoke(HERE / "smoke.py", "--pack", pack, "--out", out / "smoke", "--feed", feed,
           "--rid", args.rid, *native)
    invoke(harness / "run.py", "--out", out / "cross", *common, "--runtime-pair")
    check_archives(read(out / "cross/candidate/packages.json"), info)
    if args.rid.startswith("linux-"):
        invoke(harness / "p6.py", "--feed", feed, "--out", out / "p6-before", "--expect-leak")
        invoke(harness / "p6.py", *common, "--out", out / "p6-after")
        check_archives(read(out / "p6-after/packages.json"), info)
        require(read(out / "p6-before/inputs.json") == read(out / "p6-after/inputs.json"),
                "P6 controls changed")
    portable = read(out / "smoke/portable.json")
    portable["manifestDigests"] = read(out / "cross/candidate/net10.0-csm.json")
    portable["checks"] = read(out / "cross/results.json")
    portable["orderedScanManifestPlanApply"] = logical_digest(out / "cross/candidate-to-candidate-net10.0.jsonl")
    check_contract(portable["checks"])
    require(len(portable["manifestDigests"]) == 48, "missing CSM digests")
    (evidence / "portable.json").write_bytes(
        (json.dumps(portable, sort_keys=True, indent=2) + "\n").encode("utf-8"))

    for tfm in ("net8.0", "net10.0"):
        runtime = json.loads((hosts / "selected" / f"qualified-{tfm}.json").read_bytes())["runtime"]
        require(runtime["rid"] == args.rid, f"unexpected runtime: {runtime}")
    write(evidence / "run.json", dict(commit=commit, pair=info, rid=args.rid, mode=args.mode,
                                      sources=sha(pack / "sources.json"), scope=args.scope,
                                      corpus=sha(corpus / "inputs.json")))
    if args.mode != "contract":
        blocks = sequence.BLOCKS if args.scope == sequence.SCOPE and args.mode == "verify" else 10
        invoke(HERE / "collect.py", "--hosts", hosts, "--corpus", corpus,
               "--out", out / "paired", "--group", args.mode, "--selected", "selected",
               "--number", args.number, "--tfm", args.tfm, "--n", blocks)
        invoke(HERE / "evaluate.py", out / "paired")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--mirror", type=Path)
    parser.add_argument("--compiler-feed", type=Path)
    parser.add_argument("--rid", required=True, choices=["linux-x64", "linux-arm64", "win-x64"])
    parser.add_argument("--scope", required=True,
                        choices=["cleanup", "dispatch", "integrity", "dispatch-integrity", sequence.SCOPE])
    parser.add_argument("--mode", required=True, choices=["contract", "pair", "patch", "verify", "dispatch", "encoder"])
    parser.add_argument("--tfm", choices=["net8.0", "net10.0"], default="net10.0")
    parser.add_argument("--batch", required=True)
    parser.add_argument("--number", type=int)
    args = parser.parse_args()
    if args.mode == "verify" and "integrity" not in args.scope:
        parser.error("verification needs the extra API")
    if args.mode == "dispatch" and args.scope != "dispatch":
        parser.error("dispatch confirmation isolates the scanner change in Core")
    if args.mode == "encoder" and args.scope != "cleanup":
        parser.error("the encoder comparison needs the cleanup-only pair")
    if args.mode == "patch" and args.tfm != "net10.0":
        parser.error("Patching requires net10.0")
    if args.mode != "contract" and (args.number is None or not 1 <= args.number <= 999):
        parser.error("choose a new run number")
    if args.mode in ("dispatch", "encoder") and len(args.batch) > 20:
        parser.error("reserve the final batch character for the alternate lanes")
    run(args)
