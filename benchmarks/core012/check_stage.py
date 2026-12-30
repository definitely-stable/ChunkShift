"""Test a staged reduction, its real fuzz dumps and the production scanner."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET

import sequence
from hosts import packages, require, sha, write
from stage_tests import CORE, PATCH, SCANNER, prepare


def check_coverage(names, suite, settings, seeds=()):
    methods = [name.split("(", 1)[0].split(".") for name in names]
    require(all(len(parts) >= 2 for parts in methods), "expected fully qualified test names")
    classes = Counter(parts[-2] for parts in methods)
    if suite == "patch":
        for name in ("ApplyFailurePointTests", "ApplyInPlaceTests", "ApplyRepeatedChunkTests",
                     "ApplyChunkingCheckTests", "ApplyVectorTests", "CspApplyFuzzTests"):
            require(classes[name], f"missing {name}")
        pending = [name.split("PendingFileTests.")[-1] for name in names if ".PendingFileTests." in name]
        for method in ("DisposeFailure_PropagatesErrorAndDeletesUncommittedFile",
                       "CommitCloseFailure_DisposalPreservesFirstErrorAndCleansUp"):
            for existing in ("False", "True"):
                require(pending.count(f"{method}(existing: {existing})") == 1, f"incomplete {method}")
        require("DisposeFailure_DeleteFailureCannotReplaceCloseError" in pending, "missing deletion fault")
    elif suite.startswith("core-"):
        require(classes["ScannerDifferentialFuzzTests"], "missing scanner checks")
        for name, flag in (("FastCdcAvx2Tests", "dispatch"), ("VerifyContentIntegrityTests", "integrity"),
                           ("VerifyIntegrityBufferTests", "integrity")):
            require(bool(classes[name]) == settings[flag], f"wrong scope for {name}")
        if settings["integrity"]:
            d1 = "DeclaredDifferenceD1_FixedSliceManifest_AcceptedOnlyByIntegrityOnly"
            require(any(parts[-1] == d1 for parts in methods), f"missing {d1}")
            if settings.get("sequential"):
                sequence.check_coverage(names)
            else:
                for method in ("Parallel_CancellationAfterProducerCompletion_CannotValidateUnreadContent",
                               "Parallel_ThrowingAbortCallback_PreservesInvalidManifestError",
                               "Parallel_ThrowingAbortCallback_PreservesPositionedReadError"):
                    require(any(parts[-1] == method for parts in methods), f"missing {method}")
    elif suite in ("csm-fuzz", "csp-fuzz"):
        trials = ["CsmReaderFuzzTests.MutatedManifests_AreClassifiedWithinBoundsAndConsistently"]
        if suite == "csp-fuzz":
            trials = ["CspApplyFuzzTests.MutatedPatches_AreClassifiedWithinBoundsAndConsistently",
                      "ZstdFrameFuzzTests.MutatedFrames_AreMalformedOrDecodeWithinTheDestination"]
            require(any(n.endswith(".CspApplyFuzzTests.ValidReplacementTarget_UsesItsOwnPinnedDigest")
                        for n in names), "missing replacement target check")
        for trial in trials:
            found = Counter(name.split(trial, 1)[1] for name in names if "." + trial in name)
            require(seeds and found == Counter(f"(seed: {s})" for s in seeds), f"incomplete {trial}")
    elif suite == "create":
        require(len(names) == 1 and names[0].endswith(
            ".PatchCreationTests.ScenarioPatches_AreDumpedWhenTheEnvironmentVariableIsSet"),
            "wrong patch generation test")


def counts(path, suite=None, settings=None, seeds=()):
    report = ET.parse(path)
    totals = report.find(".//{*}Counters").attrib
    rows = report.findall("./{*}Results/{*}UnitTestResult")
    require(rows and all(len(rows) == int(totals[key]) for key in ("total", "executed", "passed"))
            and all(row.get("outcome") == "Passed" for row in rows), f"missing or failed tests in {path}")
    if suite is not None:
        check_coverage([r.attrib["testName"] for r in rows], suite, settings, seeds)
    return len(rows)


def check_dumps(directory, key, seeds, suffix, cases=None):
    files = sorted(directory.glob(key + "-*.jsonl"))
    require({p.stem for p in files} == {f"{key}-{s:x}" for s in seeds}, f"unexpected {key} seeds")
    result = {}
    seen = set()
    prefix = "frame-" if key == "frames" else "case-"
    for p in files:
        rows = p.read_bytes().splitlines()
        length = len(rows)
        require(length and (cases is None or length == cases), f"missing or incomplete dump {p}")
        start = prefix + p.stem.split("-")[1] + "-"
        for i, line in enumerate(rows):
            name = json.loads(line)["file"]
            require(name not in seen and name.startswith(start) and name.endswith(suffix)
                    and name[len(start):-len(suffix)].isdecimal(), f"duplicate or misplaced case in {p}")
            if key == "frames":
                require(name == f"{start}{i}{suffix}", f"wrong frame iteration in {p}")
            seen.add(name)
        result[p.name] = {"sha256": sha(p), "rows": length}
    require(seen == {f.name for f in directory.glob(prefix + "*" + suffix) if f.is_file()},
            f"dump files and verdicts differ for {suffix}")
    return result


def check(work, number, feed):
    root, evidence = work / "staged", work / "evidence/staged"
    evidence.mkdir(parents=True)
    pack = work / "packs/selected"
    prepare(pack, root)
    staging = root / "staging.json"
    settings = json.loads(staging.read_bytes())["settings"]
    (evidence / "staging.json").write_bytes(staging.read_bytes())
    summary = {"number": number, "stage": sha(staging)}

    def invoke(*args, env=None, capture=False):
        command = list(map(str, args))
        with (evidence / "commands.jsonl").open("a", encoding="utf-8") as commands:
            print(json.dumps(dict(command=command, settings=env)), file=commands)
        print(*command, flush=True)
        return subprocess.run(command, cwd=root, env=os.environ | (env or {}),
                              stdout=subprocess.PIPE if capture else None, check=True).stdout

    def test(name, project, tfm, expression=None, *, seeds=(), **environment):
        target = evidence / (name + ".trx")
        match = ["--filter", expression] if expression else []
        if seeds:
            environment["CHUNKSHIFT_FUZZ_SEEDS"] = ",".join(map(str, seeds))
        invoke("dotnet", "test", project, "-f", tfm, "-c", "Release", "--no-restore", "--no-build",
               "--logger", "trx;LogFileName=" + target.name, "--results-directory", evidence,
               *match, env=environment)
        summary[name] = counts(target, name, settings, seeds)

    sources = ["--source", feed.resolve() if feed else "https://api.nuget.org/v3/index.json",
               "--configfile", packages.CONFIG, "--packages", work / "test-packages"]
    flags = ["ChunkShift.slnx", "-m:1", "--disable-build-servers", "-p:PackageValidationBaselineVersion=0.1.1"]
    invoke("dotnet", "restore", *flags, *sources)
    for project in (CORE, PATCH):
        assets = json.loads((root / project / "obj/project.assets.json").read_bytes())
        packages.check_restore(assets, work / "test-packages")
    invoke("dotnet", "build", *flags, "-c", "Release", "--no-restore")
    test("patch", PATCH, "net10.0")
    for tfm in ("net8.0", "net10.0"):
        test("core-" + tfm, CORE, tfm)

    py = [sys.executable, "-B"]
    invoke(*py, "tools/reference/fastcdc_reference.py", "--verify")
    invoke(*py, "tools/csm-fixtures/blake3_reference.py")
    for prefix, project in (("csm", CORE), ("csp", PATCH)):
        vectors = f"{project}/Fixtures/{prefix.capitalize()}V1"
        invoke(*py, f"tools/{prefix}-fixtures/generate.py", "--verify", vectors)
    invoke(*py, "tools/csp-fixtures/forward_apply.py", "--vectors", PATCH + "/Fixtures/CspV1")
    invoke(*py, "-m", "unittest", "discover", "-s", "tools/csp-fixtures", "-p", "test_*.py")

    scanner = evidence / "scanner"
    invoke(*py, SCANNER, "--run-number", number, "--iterations", 160, "--results", scanner)
    logical = json.loads((scanner / "semantic.json").read_bytes())
    canonical = evidence / "scanner.json"
    canonical.write_bytes((json.dumps(logical, indent=2, sort_keys=True) + "\n").encode())
    summary["scanner"] = sha(canonical)

    base = (number % (2**27)) * 16
    csm = work / "csm-fuzz"
    seeds = list(range(base, base + 4))
    test("csm-fuzz", CORE, "net10.0",
         "FullyQualifiedName~ChunkShift.Tests.Fuzzing&FullyQualifiedName!~ScannerDifferentialFuzzTests",
         seeds=seeds, CHUNKSHIFT_FUZZ_ITERATIONS="5000",
         CHUNKSHIFT_FUZZ_DUMP=str(csm))
    summary["csm"] = check_dumps(csm, "verdicts", seeds, ".csm")
    invoke(*py, "tools/csm-fixtures/decode.py", "--compare", csm)

    output = work / "created"
    test("create", PATCH, "net10.0", "FullyQualifiedName~ScenarioPatches_AreDumped",
         CHUNKSHIFT_CSP_DUMP=str(output))
    created = {}
    for path in sorted(output.glob("*.csp")):
        result = json.loads(invoke(*py, "tools/csp-fixtures/decode.py", path, "--base-manifest",
                                   path.with_suffix(".base.csm"), "--base", path.with_suffix(".base.bin"),
                                   capture=True))
        target = path.with_suffix(".target.sha256").read_text(encoding="utf-8").strip()
        require(result["verdict"] == "valid" and result["outputSha256"] == target, f"wrong output: {path}")
        created[path.name] = {"patch": sha(path), "target": target}
    require(len(created) == 16, "incomplete patch scenario set")
    summary["created"] = created

    csp = work / "csp-fuzz"
    seeds = list(range(base + 8, base + 12))
    if 22058 not in seeds:
        seeds.append(22058)
    test("csp-fuzz", PATCH, "net10.0", "FullyQualifiedName~ChunkShift.Patching.Tests.Fuzzing",
         seeds=seeds, CHUNKSHIFT_FUZZ_ITERATIONS="2000",
         CHUNKSHIFT_FRAME_FUZZ_ITERATIONS="10000", CHUNKSHIFT_FUZZ_DUMP=str(csp))
    summary["csp"] = check_dumps(csp, "verdicts", seeds, ".csp")
    summary["frames"] = check_dumps(csp, "frames", seeds, ".zst", 10000)
    failures = []
    for script, action in (("decode", "--compare"), ("forward_apply", "--compare"),
                           ("decode", "--compare-frames")):
        try:
            invoke(*py, f"tools/csp-fixtures/{script}.py", action, csp)
        except subprocess.CalledProcessError:
            failures.append((script, action))
    require(not failures, f"independent checks failed: {failures}")
    write(evidence / "summary.json", summary)
    print("Staged source contracts passed", sha(evidence / "summary.json"), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, required=True, help="directory of a completed package build")
    parser.add_argument("--run-number", type=int, required=True)
    parser.add_argument("--feed", type=Path, help="optional test dependency mirror")
    args = parser.parse_args()
    require(args.run_number >= 0, "negative run number")
    check(args.work.resolve(), args.run_number, args.feed)
