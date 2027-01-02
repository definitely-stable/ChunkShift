"""Replay the pair's recorded geometry and statistics, with no .NET or image dependency."""
import gzip
import hashlib
import json
import math
from pathlib import Path
from statistics import median
import struct
import sys

SUITES = ("blake3", "sha256")
PAIR = ("C0H", "Z1-L3")
HOLDOUT = {
    "code-text-holdout": (156, 12582912, "8a24fbbfc7e3", 0),
    "managed-binary-holdout": (177, 12582912, "6d3ae3ffb1d4", 0),
    "game-asset-mixed-holdout": (71, 6892642, "3f8ca7f9e4e3", 27),
    "incompressible-ctrl-holdout": (66, 5418892, "52f204670200", 66),
}
BACKEND = {"linux-x64": "sse42-x64", "win-x64": "sse42-x64", "linux-arm64": "arm64-crc"}


def require(ok, label):
    if not ok:
        raise ValueError(label)


def schedule(n):
    return [int.from_bytes(hashlib.sha256(struct.pack("<II", 20261227, i)).digest()[:4], "little") % n
            for i in range(256)]


def rounded(value, expected, decimals=2):
    require(abs(value - expected) <= 0.50001 * 10**-decimals, f"{value} != {expected}")


def check_row(row, builds, blocks, raw, stored, control):
    n = len(raw)
    size = sum(raw)
    indexes = schedule(n)
    logical = sum(raw[i] for i in indexes)
    fetched = sum(stored[i] for i in indexes)
    unwraps = sum(stored[i] < raw[i] for i in indexes)
    coded = [s for r, s in zip(raw, stored) if s < r]
    scratch = 0 if control else max(raw) + max(coded, default=0)
    metadata = 168 + 68*n if control else 200 + 100*n
    require((row["split"], row["is_raw"], row["level"], row["group_bound_bytes"],
             row["max_chunks_per_group"], row["logical_equivalence"]) ==
            ("holdout", control, 0 if control else 3, 262144, 1, "EXACT_SHA256_AND_CHUNKID"), "lane")
    require((row["raw_bytes"], row["payload_bytes"], row["metadata_bytes"], row["physical_bytes"],
             row["packv1_equiv_physical_bytes"], row["chunks"], row["groups"], row["raw_groups"],
             row["scratch_bytes"], row["rand_decoder_unwraps"], row["seq_decoder_unwraps"]) ==
            (size, sum(stored), metadata, sum(stored)+metadata, sum(stored)+168+68*n, n, n,
             n-len(coded), scratch, unwraps, len(coded)), "storage counters")
    for key in ("physical_bytes", "packv1_equiv_physical_bytes"):
        rounded(row["savings_vs_c0h_pct" if key == "physical_bytes" else "packv1_equiv_savings_pct"],
                100*(1 - row[key]/(size+168+68*n)), 3)
    for k, amp in (("rand_fetch", fetched/logical), ("seq_fetch", sum(stored)/size),
                   ("rand_decode", 1), ("seq_decode", 1)):
        rounded(row[k + "_amp"], amp, 4)
    for m in blocks:
        require(all(math.isfinite(x) and x >= 0 for x in m.values()) and
                0 < m["RandP50Us"] <= m["RandP95Us"] <= m["RandP99Us"] and m["SeqMibPerSec"] > 0,
                "invalid observation")
        require((m["RandLogical"], m["RandFetched"], m["RandDecoded"], m["RandUnwraps"],
                 m["SeqFetched"], m["SeqDecoded"], m["SeqUnwraps"], m["ScratchBytes"]) ==
                (logical, fetched, logical, unwraps, sum(stored), size, len(coded), scratch), "read counts")

    rounded(row["encode_mib_s"], median(b["mib"] for b in builds))
    rounded(row["encode_cpu_ms"], median(b["cpuMs"] for b in builds))
    require(row["encode_alloc_bytes"] == builds[-1]["lastAlloc"], "encode allocation")
    measured = blocks[1:]  # block -1 is the unscored warmup
    for target, key, digits in (
            ("verify_wall_ms", "VerifyMs", 3), ("verify_alloc_bytes", "VerifyAlloc", 0),
            ("rand_p50_us", "RandP50Us", 2), ("rand_p95_us", "RandP95Us", 2),
            ("rand_p99_us", "RandP99Us", 2), ("rand_alloc_bytes", "RandAlloc", 0),
            ("seq_mib_s", "SeqMibPerSec", 2), ("seq_cpu_ms", "SeqCpuMs", 2),
            ("seq_alloc_bytes", "SeqAlloc", 0), ("peak_working_set_bytes", "PeakWsBytes", 0)):
        rounded(row[target], median(m[key] for m in measured), digits)
    p95 = [m["RandP95Us"] for m in measured]
    rounded(row["rand_p95_min_us"], min(p95))
    rounded(row["rand_p95_max_us"], max(p95))
    return median(p95), median(m["SeqMibPerSec"] for m in measured)


def validate(report):
    host = report["host"]
    require(report["phase"] == host["experiment"] == "REPO-COMP-005" and
            host["historical_commit"] == "73dae5419327e337089e3d747ecf3c2faa52cad5" and
            host["python"].startswith("3.14.") and report["runtime"].startswith(".NET 10.") and host["sdk"].startswith("11.") and
            report["arch"].lower() == host["platform"].split("-")[1] and
            report["crc_backend"] == BACKEND[host["platform"]] and not host["dirty"] and
            report["measured_blocks"] == 5 and report["random_requests_per_block"] == 256 and
            report["negative_controls"] == ["p0-payload", "resealed-cslab3-payload"] and
            0 < report["worker_seconds"] <= report["trial_seconds"] <= 120, "execution contract")
    cases = [(s, c) for s in SUITES for c in HOLDOUT]
    rows = [(*case, v) for case in cases for v in PAIR]
    for key, order in (
            ("corpora", cases), ("audit", cases), ("matrix", rows), ("retained_images", rows),
            ("stage_attribution", [(*case, PAIR[1]) for case in cases if case[1] in list(HOLDOUT)[:2]]),
            ("builds", [(*r, b) for r in rows for b in range(3)]),
            ("observations", [(*case, v, b) for case in cases for b in range(-1, 5)
                              for v in (PAIR if b % 2 == 0 else PAIR[::-1])])):
        require([tuple(r[k] for k in ("suite", "corpus", "variant", "b", "block") if k in r)
                 for r in report[key]] == order, key + " order")
    for p in report["stage_attribution"]:
        require(p["total_stage_ms"] > 0 and abs(
            sum(v for k, v in p.items() if k.endswith("_share_pct")) - 100) <= 0.036, "stage coverage")
    for i, corpus in enumerate(report["corpora"]):
        n, size, prefix, fallback = HOLDOUT[corpus["corpus"]]
        a = report["audit"][i]
        raw, stored = zip(*a["lengths"])
        require(len(raw) == corpus["unique_chunks"] == n and sum(raw) == corpus["raw_bytes"] == size
                and all(0 < s <= r <= 262144 for r, s in a["lengths"])
                and sum(r == s for r, s in a["lengths"]) == fallback
                and corpus["split"] == "holdout"
                and a["logical"] == corpus["logical_sha256"] and a["logical"].startswith(prefix)
                and a["random"] == corpus["random_sha256"], "holdout")
        if i >= len(HOLDOUT):
            other = report["audit"][i-len(HOLDOUT)]
            require(all(other[k] == a[k] for k in ("logical", "random", "lengths", "payload")), "suite drift")
        for j in (2*i, 2*i+1):
            row = report["matrix"][j]
            image = report["retained_images"][j]
            builds = report["builds"][3*j:3*j+3]
            require(image["file_sha256"] == builds[-1]["fileSha"] == a[PAIR[j%2]]
                    and (j%2 == 0 or all(b["fileSha"] == image["file_sha256"] for b in builds))
                    and image["logical_sha256"] == a["logical"] and
                    all(row[k] == image[k] for k in ("physical_bytes", "raw_bytes", "chunks", "groups", "raw_groups")),
                    "audit image")
            obs = [b["m"] for b in report["observations"][12*i:12*i+12] if b["variant"] == row["variant"]]
            p95, seq = check_row(row, builds, obs, raw, raw if j%2 == 0 else stored, j%2 == 0)
            if j%2 == 0:
                baseline = p95, seq
            rounded(row["rand_p95_ratio_vs_c0h"], p95/baseline[0], 3)
            rounded(row["seq_mib_ratio_vs_c0h"], seq/baseline[1], 3)
    return (host["commit"], host["definition"], [{k: v for k, v in a.items() if k != "C0H"}
                                                for a in report["audit"]])


if __name__ == "__main__":
    require(len(sys.argv) in (2, 4), "supply one capture or all three hosted archives")
    platforms = set()
    for path in sys.argv[1:]:
        data = json.loads(gzip.decompress(Path(path).read_bytes()))
        signature = validate(data)
        if platforms:
            require(signature == expected, "cross-host image or source drift")
        expected = signature
        platforms.add(data["host"]["platform"])
        print(data["host"]["run_id"], data["crc_backend"], "16 cells / 96 observations verified")
        for r in data["matrix"][1::2]:
            print(r["suite"], r["corpus"], "p95", r["rand_p95_ratio_vs_c0h"], "seq", r["seq_mib_ratio_vs_c0h"])
    require(len(sys.argv) == 2 or platforms == set(BACKEND), "host coverage")
