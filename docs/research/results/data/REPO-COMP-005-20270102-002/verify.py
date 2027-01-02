"""Independent, stdlib-only replay of the retained hosted pair. No original packs required."""
import gzip
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
import struct

HERE = Path(__file__).resolve().parent
RECEIPTS = "ee9617a2a1b61b518a21d3ce596abd410f84fdf428cd4329e5610a51f93bba44"
# Canonical audit rows of REPO-COMP-005/001 excluding random P0 file identities.
LOCAL = "aba18fb563c0e84b84998258a2583d9d3af1dc503c7e75edb0d6525641d95498"
FAMILIES = ("code-text", "managed-binary", "game-asset-mixed", "incompressible-ctrl")
LANES = ("C0H", "Z1-L3")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(blob):
    return sha256(blob).hexdigest()


def read(path, pin):
    raw = (HERE / path).read_bytes()
    require(digest(raw) == pin, path)
    return raw


def verify(meta, platform, data):
    host = data["host"]
    claim = meta["artifacts"][platform]
    original = json.dumps(host, indent=2)
    if platform == "win-x64":
        original = original.replace("\n", "\r\n")
    require(digest(original.encode()) == claim["host_sha256"], "host.json")
    day = host["started_utc"][:10].replace("-", "")
    run = f"REPO-COMP-005/RUN-{day}-101-{meta['merged'][:7]}-{platform}"
    require(run == claim["run_id"] == host["run_id"] and host["commit"] == meta["merged"]
            and host["platform"] == platform and host["dirty"] is False
            and host["job"] == meta["run"] and host["attempt"] == str(meta["attempt"]), "identity")
    require(host["definition"] == meta["definition_sha256"] and all(
        host[k] == meta[k] for k in ("source_set", "driver", "p0_verifier", "historical_commit")), "sources")
    backend = "arm64-crc" if platform == "linux-arm64" else "sse42-x64"
    require(data["crc_backend"] == backend and data["arch"].lower() == platform.split("-")[1]
            and data["runtime"] == ".NET 10.0.16" and host["sdk"] == "11.0.101"
            and 0 < data["worker_seconds"] <= data["trial_seconds"] <= 120, "execution")
    logical = [{k: v for k, v in row.items() if k != "C0H"} for row in data["audit"]]
    require(digest(json.dumps(logical, sort_keys=True, separators=(",", ":")).encode()) == LOCAL,
            "logical, schedule, key, payload, compressed file or length drift from 001")
    require(data["negative_controls"] == ["p0-payload", "resealed-cslab3-payload"]
            and [len(data[k]) for k in ("audit", "matrix", "builds", "observations", "stage_attribution")]
            == [8, 16, 48, 96, 4], "capture counts")

    def lane_id(item):
        return item["suite"], item["corpus"], item["variant"]

    results = []
    for i, a in enumerate(data["audit"]):
        suite, family = ("blake3", "sha256")[i//4], FAMILIES[i%4]
        case = (suite, family + "-holdout")
        require((a["suite"], a["corpus"]) == case, "suite and family order")
        n = len(a["lengths"])
        draws = [int.from_bytes(sha256(struct.pack("<II", 20261227, j)).digest()[:4], "little") % n
                 for j in range(256)]
        blocks = data["observations"][12*i:12*i+12]
        expected = [(b, (*case, v)) for b in (-1, 0, 1, 2, 3, 4)
                    for v in (LANES if b % 2 == 0 else LANES[::-1])]
        require([(row["block"], lane_id(row)) for row in blocks] == expected, "warmup and block order")
        latencies, rates = [], []
        for lane, name in enumerate(LANES):
            ix = 2*i + lane
            builds = data["builds"][ix*3:ix*3+3]
            require([(lane_id(b), b["b"]) for b in builds] == [((*case, name), b) for b in range(3)]
                    and builds[-1]["fileSha"] == a[name], "build order and file identity")
            row = data["matrix"][ix]
            raw, stored = zip(*a["lengths"])
            if not lane:
                stored = raw
            require(lane_id(row) == (*case, name) and row["payload_bytes"] == sum(stored)
                    and row["raw_groups"] == sum(r == s for r, s in zip(raw, stored))
                    and row["physical_bytes"] == sum(stored) + (200+100*n if lane else 168+68*n), "geometry")
            samples = [b["m"] for b in blocks if b["variant"] == name]
            for m in samples:
                require(m["RandDecoded"] == m["RandLogical"] == sum(raw[j] for j in draws)
                        and m["RandFetched"] == sum(stored[j] for j in draws)
                        and m["RandUnwraps"] == sum(raw[j] > stored[j] for j in draws)
                        and m["SeqDecoded"] == sum(raw) and m["SeqFetched"] == sum(stored)
                        and m["SeqUnwraps"] == n-row["raw_groups"], "per-block byte ledger")
            latencies.append([m["RandP95Us"] for m in samples[1:]])
            rates.append([m["SeqMibPerSec"] for m in samples[1:]])
        for values, field in ((latencies, "rand_p95_ratio_vs_c0h"), (rates, "seq_mib_ratio_vs_c0h")):
            ratio = median(values[1]) / median(values[0])
            require(abs(ratio-row[field]) <= 0.000501, "unrounded ratio of medians")
        results.append((family, latencies, rates))
        print(platform, suite, family, row["rand_p95_ratio_vs_c0h"], row["seq_mib_ratio_vs_c0h"])
    return results


def main():
    meta = json.loads(read("receipts.json", RECEIPTS))
    results = []
    for tag in ("linux-x64", "linux-arm64", "win-x64"):
        payload = read(tag + ".json.gz", meta["artifacts"][tag]["gzip_sha256"])
        results.extend(verify(meta, tag, json.loads(gzip.decompress(payload))))
    for raw in (False, True):
        for first in (0, 1):
            pairs = [(p[1][b]/p[0][b], t[1][b]/t[0][b]) for family, p, t in results
                     if (family == FAMILIES[-1]) == raw for b in range(first, 5, 2)]
            print("all-raw" if raw else "coded", LANES[first], "first", len(pairs),
                  "pairs, p95 > 1", sum(p > 1 for p, _ in pairs), "seq < 1", sum(t < 1 for _, t in pairs))


if __name__ == "__main__":
    main()
