"""Record and replay the manual REPO-PACK-001 differential job. See PACK-V1.md."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys


LAB = Path(__file__).resolve().parent
ROOT = LAB.parents[1]
WORKFLOW = ".github/workflows/repository-pack-v1.yml"
IDENTITY = dict(experiment="REPO-PACK-001", issues=[144], machine="x86_64", protocol=f"{WORKFLOW}#differential",
                reader="ChunkShift.Repository.PackLab net10.0 Release JIT", isolation="one job, serial batches")
RAW = ("start.json", "head.txt", "status.txt", "dotnet.txt", "vectors.log", "windows.json", "run.log")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def serial(first, lane, attempt):
    for value in (first, attempt):
        require(isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,2}", value), "Invalid serial or attempt")
    block = int(first) + 7 * (int(attempt) - 1)
    require(block + 6 <= 999, "Dispatch again with a fresh block of seven serials (first 1 to 993)")
    require(lane in ("0", "1", "2", "3", "4", "5", "6"), "Invalid lane")
    return block + int(lane)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def utc():
    return datetime.now(timezone.utc).isoformat()


def run_id(first, attempt, head, started):
    n = serial(first, "6", attempt)
    return f"REPO-PACK-001/RUN-{started[:10].replace('-', '')}-{n:03}-{head[:7]}-linux-x64"


def source():
    git = ["git", "-C", ROOT]
    head = subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()
    tree = subprocess.check_output([*git, "ls-tree", "-r", head, "--", WORKFLOW, LAB.relative_to(ROOT).as_posix(),
                                    "tools/csm-fixtures/blake3_reference.py", "global.json",
                                    "Directory.Build.props", "Directory.Packages.props",
                                    "src/ChunkShift", "src/ChunkShift.Repository"])
    return dict(head=head, dirty=bool(subprocess.check_output([*git, "status", "--porcelain"])),
                definition_sha256=hashlib.sha256(tree).hexdigest())


def begin(out, first):
    attempt = os.environ["GITHUB_RUN_ATTEMPT"]
    require(platform.system() == "Linux" and platform.machine() == IDENTITY["machine"], "Expected Linux x64")
    metadata = source()
    require(metadata["head"] == os.environ["GITHUB_SHA"] and not metadata["dirty"], "Wrong or dirty checkout")
    from compression import zstd
    started = utc()
    metadata.update(run_id=run_id(first, attempt, metadata["head"], started), started=started,
                    first_serial=first, attempt=attempt,
                    dispatch=os.environ["GITHUB_RUN_ID"], os=platform.platform(),
                    cpu=next(line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                             if line.startswith("model name")),
                    python=sys.version.split()[0], zstd=zstd.zstd_version_info, **IDENTITY)
    out.mkdir()
    (out / "start.json").write_text(json.dumps(metadata, indent=2) + "\n")
    print(metadata["run_id"], flush=True)


def results(out, finished):
    start = json.loads((out / "start.json").read_bytes())
    a, b = map(datetime.fromisoformat, (start["started"], finished))
    require(a.tzinfo == b.tzinfo == timezone.utc and a <= b, "Expected ordered UTC timestamps")
    for key, value in source().items():
        require(start[key] == value, f"Source changed: {key}")
    require(start["dirty"] is False and not (out / "status.txt").read_bytes() and
            (out / "head.txt").read_text().strip() == start["head"], "Wrong or dirty checkout")
    expected = run_id(start["first_serial"], start["attempt"], start["head"], start["started"])
    require(start["run_id"] == expected, "RunId mismatch")
    require(IDENTITY.items() <= start.items() and start["dispatch"].isdigit() and start["cpu"] and
            start["os"].startswith("Linux") and re.fullmatch(r"3\.14\.[0-9]+", start["python"]) and
            len(start["zstd"]) == 3, "Invalid job identity")
    dotnet = (out / "dotnet.txt").read_text()
    sdk = re.search(r"(?m)^\.NET SDK:\n[ \t]*Version:[ \t]*(11\.0\.[0-9]+)[ \t]*$", dotnet)
    apps = re.findall(r"(?m)^[ \t]*Microsoft\.NETCore\.App (10\.0\.[0-9]+) \[.+\]$", dotnet)
    require(sdk and apps, "Missing SDK 11 or Microsoft.NETCore.App 10.0.x")
    vector = sha(LAB / "v1-vectors/vectors.json")
    require((out / "vectors.log").read_text().strip() == f"Pack v1: 44 vectors, SHA-256 {vector}", "Vector drift")
    windows = json.loads((out / "windows.json").read_bytes())
    single = windows["singleSegment"]
    require(windows["seed"] == 144 and windows["levels"] == [1, 3, 7, 10, 19] and
            windows["windowLogs"] == [10, 11, 12, 14, 16, 17, 18, 19, 20] and
            windows["cases"] == 315 and single["cases"] == 455, "Window coverage")
    diff = json.loads((out / "run.log").read_bytes())
    checks = diff["checks"]
    require(diff["python"] == start["python"] and diff["zstd"] == windows["zstd"] == start["zstd"],
            "Oracle runtime drift")
    # The 41-case schedule forces seven successes then 31 rejections.
    # Three unconstrained cases may go either way. The last 18 are fixed.
    cycles, tail = divmod(65_536, 41)
    min_accept = 11 + cycles * 7 + min(tail, 7)
    min_reject = 33 + cycles * 31 + min(max(tail - 7, 0), 31)
    require(diff["seed"] == 144 and diff["start"] == 0 and diff["allCuts"] is False and
            diff["generated"] == 65536 and diff["crossChecked"] == 65536 + 44 and
            checks.keys() == {"ACCEPT", "REJECT"} and all(type(v) is int and v > 0 for v in checks.values()) and
            checks["ACCEPT"] >= min_accept and checks["REJECT"] >= min_reject and
            sum(checks.values()) == diff["crossChecked"], "Differential coverage")
    corpora = {name: data["corpusSha256"] for name, data in
               (("windows", windows), ("single_segment", single), ("differential", diff))}
    require(all(re.fullmatch("[0-9a-f]{64}", digest) for digest in corpora.values()), "Invalid corpus SHA-256")
    return dict(run_id=expected, attempt=start["attempt"], started=start["started"], sdk=sdk[1],
                installed_runtimes=apps, corpus_sha256=corpora, checks=checks)


def files(out):
    return {name: sha(out / name) for name in RAW if (out / name).is_file()}


def finish(out, outcome):
    receipt = dict(status="failed", outcome=outcome, finished=utc(), raw_sha256=files(out))
    try:
        start = json.loads((out / "start.json").read_bytes())
        receipt.update(run_id=start["run_id"], attempt=start["attempt"])
        require(outcome == "success", f"Campaign outcome: {outcome}")
        receipt.update(results(out, receipt["finished"]), status="passed")
    finally:
        with (out / "receipt.json").open("x") as stream:
            json.dump(receipt, stream, indent=2)
            stream.write("\n")
        print("receipt.json SHA-256", sha(out / "receipt.json"), flush=True)


def verify(out, digest):
    path = out / "receipt.json"
    require(sha(path) == digest, "Receipt SHA-256 mismatch")
    receipt = json.loads(path.read_bytes())
    require(receipt["status"] == "passed" and receipt["outcome"] == "success", "Incomplete campaign")
    require(receipt["raw_sha256"] == files(out) and len(receipt["raw_sha256"]) == len(RAW), "Raw file mismatch")
    require(all(receipt[k] == v for k, v in results(out, receipt["finished"]).items()), "Receipt result mismatch")
    print(receipt["run_id"], "verified")


if __name__ == "__main__":
    command, path, value = sys.argv[1:]
    if command == "serial":
        print(serial(path, value, os.environ["GITHUB_RUN_ATTEMPT"]))
    else:
        {"begin": begin, "finish": finish, "verify": verify}[command](Path(path), value)
