"""One local, append-only SCAN-007 phase. See README.md for the required CPU slot."""
import argparse
import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tarfile
import traceback

from statistics007 import summarize

LAB = Path(__file__).resolve().parent
REPO = LAB.parents[2]
REL = LAB.relative_to(REPO)
EXPERIMENT = "CORE011-SCAN-007"
BASE = "4a7ffea36137d0c04a7ebb6372f7ecfded7e7b8c"
ORIGINAL_PROBE_HARNESS = "77122dfadb06470c110932fa68a42e038200fe68"
SOURCE = ["Directory.Build.props", "Directory.Packages.props", "global.json", ".editorconfig",
          "README.md", "src/ChunkShift", "benchmarks/ChunkShift.Benchmarks/Scan007BenchmarkHarness.cs",
          "benchmarks/ChunkShift.Benchmarks/Lab/DeterministicPrng.cs",
          "tests/ChunkShift.Tests/Fuzzing/ScannerDifferentialOracle.cs",
          "tests/ChunkShift.Tests/Fuzzing/FastCdcCandidateSynthesizer.cs", str(REL)]
FRAMEWORKS = ("net8.0", "net10.0")
PHASES = ("verify", "profile", "pilot", "matrix")
ORDER = (1, 2, 4, 8)
CELLS = [(topology, suite) for suite in ("blake", "sha") for topology in ("one", "eight")]
CAUSES = {
    "early-eof": "unexpected success for early-eof", "drain-eof": "unexpected success for drain-eof",
    "file-eof": "successful scan of truncated file", "cancel-stitch": "new callback after observed cancellation",
    "actual-bucket-peak": "PeakPooledBytes omitted the oversized bucket",
    "skipped-hash-accounting": "skipped speculative hash bytes were not reported",
    "failed-rent-1": "lost or duplicated worker slots",
    **{f"failed-rent-{i}": "unbalanced leases" for i in [2, 4, 6]},
}
DEFECTS = set(CAUSES)
SUITES = ("chunkshift.blake3-256.v1", "chunkshift.sha256.v1")
CASES = DEFECTS | {"oracle-4096", "oracle-262144", "mutated-delivery", "cancel-pending", "handler-fault",
                   *(mode + "-" + suite for suite in SUITES for mode in
                     ("gated-tail", "no-convergence", "tiny-reads", "file-sync", "file-async", "file-irregular"))}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write(path, data):
    with path.open("x", encoding="utf-8") as f:
        json.dump(data, f, sort_keys=True, indent=2, allow_nan=False)
        f.write("\n")


def git(*args):
    return subprocess.check_output(["git", *args], cwd=REPO)


def stamp():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def snapshot():
    values = {}
    for field in ("cpu.max", "memory.max", "cpuset.cpus.effective"):
        p = Path("/sys/fs/cgroup") / field
        values[field] = p.read_text().strip() if p.exists() else None
    model = next((s.partition(":")[2].strip() for s in Path("/proc/cpuinfo").read_text().splitlines()
                  if s.startswith("model name")), None)
    return dict(cpu=sorted(os.sched_getaffinity(0)), model=model, uname=list(platform.uname()), limits=values,
                python=sys.version, boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip())


def one(rows, kind):
    items = [row for row in rows if row["kind"] == kind]
    check(len(items) == 1, f"need exactly one row for {kind}")
    return items[0]


def verify(rows, initial):
    rejected = {x["name"] for x in rows if x["kind"] == "case" and not x["passed"]}
    cases = [x["name"] for x in rows if x["kind"] == "case"]
    summary = one(rows, "verification")
    check(set(cases) == CASES and len(cases) == summary["cases"] == len(CASES), "case selection changed")
    check(summary["failures"] == len(rejected) and rejected == (DEFECTS if initial else set()),
          f"unexpected failures {sorted(rejected)}")
    for item in rows:
        if item["kind"] == "case" and not item["passed"]:
            check(CAUSES[item["name"]] in item["error"], f"unexpected cause for {item['name']}")
    check(one(rows, "negative")["detail"], "negative control produced no diagnostic")
    coverage = [x for x in rows if x["kind"] == "coverage"]
    check(len(coverage) == 2 and {x["Maximum"] for x in coverage} == {4096, 262144}, "profile coverage lost")
    for x in coverage:
        check(x["calls"] == 160 and x["boundaries"] > 0, "oracle invocation count changed")
    witnesses = [x for x in rows if x["kind"] == "oracle"]
    check(len(witnesses) > 320, "expected 320 real calls plus the negative control")
    for row in witnesses:
        check(row["Seed"] == 20261227 and row["suite"] in SUITES, "unknown seed or suite")
        if row["splits"]:
            check(row["actual"] == row["launched"] and row["splits"] == [x["Start"] for x in row["actual"][1:]],
                  "scheduler and real split reads disagree")
    return dict(rejected=sorted(rejected), coverage=coverage, runtime=summary["runtime"]), witnesses


def binaries(directory):
    return {str(f.relative_to(directory)): sha(f) for f in sorted(directory.rglob("*"))
            if f.is_file() and f.suffix in (".dll", ".json", ".so", ".dylib", ".pdb")}


class Session:
    def __init__(self, args):
        self.args = args
        self.control = git("rev-parse", "--verify", "--end-of-options", args.control + "^{commit}").decode().strip()
        self.work = args.work.resolve()
        self.out = self.work / "evidence" / args.phase
        self.out.mkdir(parents=True, exist_ok=False)
        self.scratch = self.work / "scratch"
        self.sdk = args.sdk.resolve()
        self.corpus = args.corpus.resolve()
        self.dotnet = str(self.sdk / "dotnet")
        self.env = {
            "PATH": f"{self.sdk}:/usr/bin:/bin", "DOTNET_ROOT": str(self.sdk),
            "LANG": "C.UTF-8", "TZ": "UTC", "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
            "DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE": "true", "DOTNET_NOLOGO": "1",
            "DOTNET_MULTILEVEL_LOOKUP": "0", "DOTNET_SKIP_FIRST_TIME_EXPERIENCE": "1",
            "MSBUILDDISABLENODEREUSE": "1",
        }
        for var in ("HOME", "DOTNET_CLI_HOME", "TMPDIR", "NUGET_PACKAGES", "NUGET_HTTP_CACHE_PATH"):
            folder = self.scratch / var.lower()
            folder.mkdir(parents=True, exist_ok=True)
            self.env[var] = str(folder)

    def invoke(self, name, args, cwd=None, *, status=0):
        out = self.out / (name + ".stdout")
        err = self.out / (name + ".stderr")
        command = [self.dotnet, *map(str, args)]
        location = cwd or self.scratch
        write(self.out / (name + ".command.json"), dict(argv=command, cwd=str(location), started=stamp()))
        with out.open("xb") as stdout, err.open("xb") as stderr:
            run = subprocess.run(command, cwd=location, env=self.env, stdout=stdout, stderr=stderr,
                                 timeout=600, check=False)
        write(self.out / (name + ".status.json"), dict(exit=run.returncode, ended=stamp(),
                                                       stdoutSha256=sha(out), stderrSha256=sha(err)))
        check(run.returncode == status, f"{name} exited {run.returncode}, expected {status}")
        return out.read_text()

    def rows(self, *args, **kwargs):
        return [json.loads(line) for line in self.invoke(*args, **kwargs).splitlines()]

    def build(self, label, sha1, diagnostic):
        src = self.scratch / label
        src.mkdir()
        archive = git("archive", "--format=tar", sha1, "--", *SOURCE)
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(src, filter="data")
        props = ["-m:1", "-nr:false", "-p:UseSharedCompilation=false", "--disable-build-servers",
                 "-p:UseAppHost=false", "-p:ScanDiagnostics=" + str(diagnostic).lower()]
        proj = src / REL / "Scan007.csproj"
        self.invoke(label + "-restore", ["restore", proj, "--disable-parallel", "--source",
                                        self.args.feed.resolve(), *props], src)
        self.invoke(label + "-build", ["build", proj, "--no-restore", "-c", "Release", *props], src)

    def dll(self, label, tfm):
        file = self.scratch / label / REL / "bin" / "Release" / tfm / "ChunkShift.Benchmarks.dll"
        deps = json.loads(file.with_suffix(".deps.json").read_text())
        check("Blake3/3.1.0" in deps["libraries"], "unexpected package binding")
        return file

    def identity(self):
        return {f"{label}-{tfm}": binaries(self.dll(label, tfm).parent)
                for label in ("initial", "diagnostic", "plain") for tfm in FRAMEWORKS}

    def inputs(self):
        files = json.loads((LAB / "inputs.json").read_text())
        observed = {f: [(self.corpus / f).stat().st_size, sha(self.corpus / f)] for f in files}
        check(observed == files and len(files) == 9, "corpus mismatch")
        return observed

    def qualify(self, commit):
        results = {}
        reference = None
        for label in ("initial", "diagnostic"):
            initial = label == "initial"
            self.build(label, self.control if initial else commit, True)
            for tfm in FRAMEWORKS:
                name = label + "-" + tfm
                rows = self.rows(name, [self.dll(label, tfm), "verify"], status=int(initial))
                results[name], evidence = verify(rows, initial)
                check(results[name]["runtime"].startswith(".NET " + tfm[3:] + "."), "wrong oracle runtime")
                check(reference is None or evidence == reference, "oracle witness changed across builds")
                reference = evidence
        self.build("plain", commit, False)
        return dict(checks=results, binaries=self.identity())

    def workload(self, job):
        block, tfm, topology, suite, k = job
        name = f"b{block:02d}-{tfm}-{topology}-{suite}-k{k}"
        diagnostic = self.args.phase == "profile"
        mode = "profile" if diagnostic else "measure"
        dll = self.dll("diagnostic" if diagnostic else "plain", tfm)
        rows = self.rows(name, [dll, mode, self.corpus, topology, suite, k])
        conf = one(rows, "configuration")
        env = conf["environment"]
        check([conf[x] for x in ("topology", "suite", "k")] == [topology, suite, k], "wrong workload")
        check(env["runtime"].startswith(".NET " + tfm[3:] + ".") and env["arch"] == "X64" and
              env["segment"] == 4194304 and env["profile"] == dict(Minimum=16384, Target=65536, Maximum=262144),
              "unexpected runtime, profile or segment size")
        files = one(rows, "results")["files"]
        names = ["seq-256.bin"] if topology == "one" else [f"part-{i}.bin" for i in range(8)]
        check([x["File"] for x in files] == names and all(x["Chunks"] > 0 and x["Bytes"] * len(files) == 2**28
              and len(x["Ordered"]) == 64 for x in files), "incomplete output")
        if diagnostic:
            detail = sorted((x for x in rows if x["kind"] == "file"), key=lambda x: x["index"])
            check(len(rows) == len(files) + 3 and [x["index"] for x in detail] == list(range(len(files))),
                  "incomplete diagnostics")
            for x in detail:
                check(x["Rentals"] == x["Returns"] == (k + 2 if k > 1 else 1)
                      and x["PeakBytes"] == x["PeakPooledBytes"] == sum(x["LeasedLengths"])
                      and x["ReadCalls"] > 0 and x["BytesOffered"] >= x["BytesRead"] == 2**28 // len(files)
                      and x["SegmentsConverged"] == len(x["ConvergenceDistances"])
                      and x["PeakQueue"] == (k if k > 1 else 0), "diagnostic mismatch")
            aggregate = one(rows, "aggregate")
            check(max(x["Rentals"] for x in detail) <= aggregate["PeakLeases"] <= sum(x["Rentals"] for x in detail)
                  and max(x["PeakQueue"] for x in detail) <= aggregate["PeakQueued"] <= sum(x["PeakQueue"] for x in detail),
                  "impossible concurrent resource use")
            totals = {key: sum(x[key] for x in detail) for key in
                      ("ReadCalls", "BytesRead", "BytesOffered", "BytesCopied", "Rentals", "Returns",
                       "SegmentsTotal", "SegmentsSpeculative", "SegmentsConverged", "WastedSpeculativeBytes",
                       "SpeculativeHashSkippedBytes", "drainBytes")}
            totals["wastePctInput"] = 100 * totals["WastedSpeculativeBytes"] / totals["BytesRead"]
            row = dict(detail=detail, aggregate=aggregate, totals=totals)
        else:
            check(len(rows) == 3, "unexpected timing output")
            row = dict(timing=one(rows, "timing"))
        return dict(name=name, env=env, block=block, tfm=tfm, topology=topology, suite=suite, k=k,
                    files=files, **row)

    def plan(self):
        if self.args.phase == "profile":
            return [(0, tfm, topology, suite, k) for tfm in FRAMEWORKS for topology, suite in CELLS
                    for k in (4, 1, 2, 8)]
        return [(block, "net10.0", topology, suite, k)
                for block in range(1 if self.args.phase == "pilot" else 10)
                for topology, suite in CELLS for k in (ORDER[::-1] if block % 2 else ORDER)]

    def run(self):
        phase = self.args.phase
        commit = git("rev-parse", "HEAD").decode().strip()
        check(not git("status", "--porcelain", "--untracked-files=all"), "uncommitted source")
        check(sys.platform == "linux" and platform.machine() == "x86_64", "requires Linux x64")
        git("merge-base", "--is-ancestor", self.control, commit)
        git("merge-base", "--is-ancestor", BASE, self.control)
        check(git("rev-parse", self.control + ":" + SOURCE[6]).decode().strip() == ORIGINAL_PROBE_HARNESS,
              "pre-fix control must contain the reviewed diagnostic harness")
        for rev in (self.control, commit):
            check(not git("diff", "--name-only", BASE, rev, "--", *SOURCE[:6], *SOURCE[7:-1]),
                  "unrelated source drift")
        check(self.invoke("version", ["--version"]).strip() == "10.0.405", "wrong SDK")
        self.invoke("runtime", ["--info"])
        started = stamp()
        run = f"{EXPERIMENT}/RUN-{started[:10].replace('-', '')}-{self.args.run_id:03d}-{commit[:7]}-linux-x64"
        self.spec = dict(commit=commit, baseline=self.control, base=BASE, environment=self.env, host=snapshot(),
                         experiment=EXPERIMENT, issues=[137, 152, 153], dirty=False, compilation="JIT",
                         definition=sha(LAB / "PROTOCOL.md"), driver=sha(LAB / "run.py"),
                         statistics=sha(LAB / "statistics007.py"),
                         sdk=sha(Path(self.dotnet)), inputs=self.inputs(), corpus=str(self.corpus),
                         feed=str(self.args.feed.resolve()))
        write(self.out / "spec.json", dict(runId=run, number=self.args.run_id, phase=phase,
                                           spec=self.spec, started=started, command=sys.argv))
        if phase == "verify":
            result = self.qualify(commit)
        else:
            previous = {}
            for prior in PHASES[:PHASES.index(phase)]:
                folder = self.out.parent / prior
                previous[prior] = json.loads((folder / "summary.json").read_text())
                earlier = json.loads((folder / "spec.json").read_text())
                check(earlier["spec"] == self.spec and earlier["number"] != self.args.run_id and
                      previous[prior]["status"] == "COMPLETE", "missing or changed previous phase")
            identity = previous["verify"]["binaries"]
            check(self.identity() == identity, "assembly drift before comparison")
            jobs = self.plan()
            write(self.out / "plan.json", jobs)
            samples = []
            runtime = previous.get("profile", {}).get("runtime", {})
            reference = previous.get("profile", {}).get("reference", {})
            for job in jobs:
                obs = self.workload(job)
                key = obs["topology"] + "-" + obs["suite"]
                check(runtime.setdefault(obs["tfm"], obs["env"]) == obs["env"], "runtime changed")
                if phase == "profile" and obs["k"] == 1:
                    check(reference.setdefault(key, obs["files"]) == obs["files"], "K=1 disagreed between TFMs")
                if key in reference:
                    check(reference[key] == obs["files"], "ordered output disagrees with K=1")
                samples.append(obs)
            write(self.out / "samples.json", samples)
            check(all(reference[x["topology"] + "-" + x["suite"]] == x["files"] for x in samples),
                  "early K=4 disagrees with K=1")
            check(self.identity() == identity, "assembly drift after comparison")
            result = dict(runtime=runtime, reference=reference, observations=len(samples),
                          samplesSha256=sha(self.out / "samples.json"))
            if phase != "profile":
                result["statistics"] = summarize(samples, pilot=phase == "pilot")
        check(self.inputs() == self.spec["inputs"] and snapshot() == self.spec["host"], "input or host changed")
        write(self.out / "summary.json", dict(status="COMPLETE", ended=stamp(), **result))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=PHASES)
    parser.add_argument("--control", required=True, help="first pre-fix diagnostic commit in this checkout")
    parser.add_argument("--run-id", type=int, required=True)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--sdk", type=Path, required=True)
    parser.add_argument("--feed", type=Path, required=True)
    parser.add_argument("--corpus", type=Path, required=True)
    args = parser.parse_args()
    check(1 <= args.run_id <= 999, "use a fresh one- to three-digit sequence")
    check(not args.work.resolve().is_relative_to(REPO), "use a dedicated external lab folder")
    session = Session(args)
    try:
        session.run()
    except Exception:
        write(session.out / "failure.json", dict(status="FAILED", ended=stamp(), detail=traceback.format_exc()))
        raise
    print(session.out / "summary.json")


if __name__ == "__main__":
    main()
