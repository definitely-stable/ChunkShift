"""Test a staged reduction, its real fuzz dumps and the production scanner."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET

from hosts import packages, require, sha, write
from stage_tests import CORE, PATCH, SCANNER, prepare


def counts(path):
    report = ET.parse(path)
    totals = report.find(".//{*}Counters").attrib
    rows = report.findall("./{*}Results/{*}UnitTestResult")
    require(rows and all(len(rows) == int(totals[key]) for key in ("total", "executed", "passed"))
            and all(row.get("outcome") == "Passed" for row in rows), f"missing or failed tests in {path}")
    return len(rows)


def check_dumps(directory, key, seeds, cases=None):
    files = sorted(directory.glob(key + "-*.jsonl"))
    require({p.stem for p in files} == {f"{key}-{s:x}" for s in seeds}, f"unexpected {key} seeds")
    result = {}
    for p in files:
        length = len(p.read_bytes().splitlines())
        require(length and (cases is None or length == cases), f"missing or incomplete dump {p}")
        result[p.name] = {"sha256": sha(p), "rows": length}
    return result


def check(work, number, feed):
    root, evidence = work / "staged", work / "evidence/staged"
    evidence.mkdir(parents=True)
    pack = work / "packs/selected"
    prepare(pack, root)
    staging = root / "staging.json"
    (evidence / "staging.json").write_bytes(staging.read_bytes())
    summary = {"number": number, "stage": sha(staging)}

    def invoke(*args, env=None, capture=False):
        command = list(map(str, args))
        with (evidence / "commands.jsonl").open("a", encoding="utf-8") as commands:
            print(json.dumps(dict(command=command, settings=env)), file=commands)
        print(*command, flush=True)
        return subprocess.run(command, cwd=root, env=os.environ | (env or {}),
                              stdout=subprocess.PIPE if capture else None, check=True).stdout

    def test(name, project, tfm, expression=None, **settings):
        target = evidence / (name + ".trx")
        match = ["--filter", expression] if expression else []
        invoke("dotnet", "test", project, "-f", tfm, "-c", "Release", "--no-restore", "--no-build",
               "--logger", "trx;LogFileName=" + target.name, "--results-directory", evidence,
               *match, env=settings)
        summary[name] = counts(target)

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
         CHUNKSHIFT_FUZZ_SEEDS=",".join(map(str, seeds)), CHUNKSHIFT_FUZZ_ITERATIONS="5000",
         CHUNKSHIFT_FUZZ_DUMP=str(csm))
    summary["csm"] = check_dumps(csm, "verdicts", seeds)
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
         CHUNKSHIFT_FUZZ_SEEDS=",".join(map(str, seeds)), CHUNKSHIFT_FUZZ_ITERATIONS="2000",
         CHUNKSHIFT_FRAME_FUZZ_ITERATIONS="10000", CHUNKSHIFT_FUZZ_DUMP=str(csp))
    summary["csp"] = check_dumps(csp, "verdicts", seeds)
    summary["frames"] = check_dumps(csp, "frames", seeds, 10000)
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
