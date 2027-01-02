"""One bounded historical pair trial and offline image audits. No input bytes retained."""
from compression import zstd
from datetime import datetime, timezone
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import struct
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from check import schedule, validate
from stage import ARCHIVE, DRIVER, LAB, NAME, PREPARED, SOURCE, require, sha, source_digest

P0 = HERE.parent / "repository-pack-lab"
P0_SHA = "54b8e30459f58415ba2877c4f9d1faa98964b7291ca1504c3f28d5da2be72c26"


def rejects(action, reason):
    try:
        action()
    except ValueError as exc:
        require(reason in str(exc), "unexpected negative control")
        return
    raise ValueError("accepted corrupt payload")


def audit(build, work):
    sys.path[:0] = [str(build / LAB), str(P0)]
    from audit_a24d_comp002 import parse_cslab3
    from p0_pack_verifier import ReadLimits, verify_pack_stream

    report = json.loads((work / "a24d-results.json").read_bytes())
    limits = ReadLimits(80 << 20, 16384, 16384 * 68, 262144)
    report["audit"] = []
    for case in report["corpora"]:
        suite, corpus = case["suite"], case["corpus"]
        base = work / "retained-images" / f"{suite}_{corpus}"
        raw = Path(f"{base}_C0H.pack").read_bytes()
        encoded = Path(f"{base}_Z1-L3.pack").read_bytes()
        pack = verify_pack_stream(io.BytesIO(raw), limits)
        parsed = parse_cslab3(encoded, suite)
        n = pack.frame_count
        require(parsed["groups"] == parsed["chunks"] == n and
                struct.unpack_from("<4i", encoded, 8) == (pack.suite_code, 262144, 1, 3) and
                parsed["dict_id"] == "0"*64, "CSCLAB03 profile")
        groups = 96 + parsed["payload_bytes"]
        keys = [None] * n
        for i in range(n):
            key, ordinal = struct.unpack_from("<32sI", encoded, groups + 64*n + 36*i)
            keys[ordinal] = key.hex()
        lengths, chunks = [], []
        for i, loc in enumerate(pack.locations):
            stored, length = struct.unpack_from("<ii", encoded, groups + 32*i + 8)
            require(keys[i] == loc.chunk_id_hex and length == loc.raw_length, "ordered chunk mismatch")
            lengths.append([length, stored])
            chunks.append(memoryview(raw)[loc.offset:loc.offset+length])
        logical = sha(memoryview(raw)[64:64+parsed["raw_bytes"]])
        require(logical == parsed["logical_sha256"], "decoded bytes")
        digest = hashlib.sha256()
        for i in schedule(n):
            digest.update(chunks[i])
        if not report["audit"]:
            bad = bytearray(raw)
            bad[64] ^= 1
            rejects(lambda: verify_pack_stream(io.BytesIO(bad), limits), "Frame CRC32C mismatch")
            bad = bytearray(encoded)
            bad[96] ^= 1
            bad[-32:] = hashlib.sha256(bad[:-32]).digest()
            rejects(lambda: parse_cslab3(bad, suite), "group CRC32C mismatch")
            report["negative_controls"] = ["p0-payload", "resealed-cslab3-payload"]
        report["audit"].append({
            "suite": suite, "corpus": corpus, "lengths": lengths, "logical": logical,
            "random": digest.hexdigest(), "payload": sha(encoded[96:groups]),
            "keys": sha(bytes.fromhex("".join(keys))), "p0_mode": pack.blake3_verification_mode,
            "C0H": pack.pack_digest_hex, "Z1-L3": parsed["file_sha256"],
        })
        print("Verified", suite, corpus, n, flush=True)
    (work / "audited.json").write_text(json.dumps(report), encoding="utf-8")


def command(*args):
    return subprocess.check_output(args, text=True).strip()


def host_record(build, serial):
    require(sys.version_info[:2] == (3, 14) and sys.flags.isolated and sys.flags.no_site, "use python3.14 -I -S")
    require(source_digest(build) == PREPARED and sha((P0 / "p0_pack_verifier.py").read_bytes()) == P0_SHA,
            "unexpected staged sources or P0 oracle")
    commit = command("git", "rev-parse", "HEAD")
    require(not command("git", "status", "--porcelain") and os.getenv("GITHUB_SHA", commit) == commit,
            "require clean checkout at expected commit")
    os_id = {"Linux": "linux", "Windows": "win"}[platform.system()]
    cpu = os.getenv("PROCESSOR_IDENTIFIER")
    if os_id == "linux":
        fields = ("model name", "CPU part", "CPU architecture", "CPU implementer")
        cpu = [s for s in Path("/proc/cpuinfo").read_text().split("\n\n")[0].splitlines() if s.startswith(fields)]
    arch = {"amd64": "x64", "x86_64": "x64", "aarch64": "arm64"}[platform.machine().lower()]
    tag = f"{os_id}-{arch}"
    start = datetime.now(timezone.utc)
    require(1 <= serial <= 999, "invalid serial")
    files = ("PROTOCOL.md", "stage.py", "capture.py", "check.py")
    return {
        "experiment": "REPO-COMP-005", "issues": [138, 144, 10], "commit": commit, "dirty": False,
        "run_id": f"REPO-COMP-005/RUN-{start:%Y%m%d}-{serial:03d}-{commit[:7]}-{tag}",
        "started_utc": start.isoformat(), "platform": tag, "cpu": cpu, "os": platform.platform(),
        "sdk": command("dotnet", "--version"), "python": platform.python_version(),
        "python_zstd": zstd.zstd_version, "historical_commit": SOURCE, "source_set": ARCHIVE,
        "driver": DRIVER, "p0_verifier": P0_SHA, "definition": sha(b"".join((HERE/f).read_bytes() for f in files)),
        "job": os.getenv("GITHUB_RUN_ID"), "attempt": os.getenv("GITHUB_RUN_ATTEMPT"),
        "launch": "Release net10.0 JIT, DOTNET_PROCESSOR_COUNT=1, PROTOCOL.md",
    }


def capture(build, out, serial):
    dll = build / LAB / "bin" / "Release" / "net10.0" / (NAME + ".dll")
    host = host_record(build, serial)
    host["assembly_sha256"] = sha(dll.read_bytes())
    out.mkdir()
    (out / "host.json").write_text(json.dumps(host, indent=2), encoding="utf-8")
    print(host["run_id"], flush=True)
    start = time.monotonic()
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["dotnet", dll, tmp], check=True, timeout=115,
                       env={**os.environ, "DOTNET_PROCESSOR_COUNT": "1"})
        elapsed = time.monotonic() - start
        subprocess.run([sys.executable, "-I", "-S", "-B", __file__, "--audit", build, tmp],
                       timeout=max(0, 115-elapsed), check=True)
        report = json.loads((Path(tmp) / "audited.json").read_bytes())
    report.update(host=host, worker_seconds=elapsed, trial_seconds=time.monotonic()-start)
    raw = gzip.compress(json.dumps(report, separators=(",", ":"), allow_nan=False).encode(), mtime=0)
    (out / "results.json.gz").write_bytes(raw)
    validate(report)
    print(f"Verified in {report['trial_seconds']:.2f} s, sha256 {sha(raw)}")


if __name__ == "__main__":
    if sys.argv[1] == "--audit":
        audit(Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        capture(Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3]))
