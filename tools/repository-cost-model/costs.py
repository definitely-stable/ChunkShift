"""Apply illustrative prices only to independently replayed, pinned counters."""
from decimal import Decimal
import gzip
from hashlib import sha256
import json
from pathlib import Path
from runpy import run_path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "docs/research/results/data"
# Both labs have an audit.py. Always load by source path.
decision = run_path(str(ROOT / "tools/repository-remote-lab/audit.py"))["decision"]
audit = run_path(str(ROOT / "tools/repository-verification-lab/audit_plan.py"))["audit"]

INPUTS = {
    "REPO-REMOTE-004-20270101-001/raw-004.tsv.gz":
        "2a94b46842292fcd61a072b14320e57d8ca16abb55fdd5fb16792850a9b5b232",
    "REPO-REMOTE-006-20270101-001/local-commit.json":
        "b2940eb83ab07b191df6c05e6b29671aa2ac60eb33739364c5afaef240d1f606",
}
# Unit prices in cents, per million operations and decimal gigabyte.
CENTS = {"charged": (40, 500, 9), "included": (36, 450, 0)}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def pinned(source, expected):
    require(sha256(source).hexdigest() == expected, "source pin")
    return source


def fixed(numerator, denominator):
    return format(Decimal(numerator) / Decimal(denominator), ".6f")


def quote(logical, gets, puts, body):
    require(all(type(x) is int and x >= 0 for x in (logical, gets, puts, body)) and logical > 0, "counter")
    # Keep one integer numerator through all additions and multiplications.
    cost = {}
    for name, (get, put, gb) in CENTS.items():
        cents_times_billion = (gets * get + puts * put) * 1000 + body * gb
        cost[name] = fixed(cents_times_billion << 40, logical * 100 * 10**9)
    return dict(logical=logical, gets=gets, puts=puts, body=body,
                body_ratio=fixed(body, logical), usd_per_tib=cost)


def tcp(records):
    result = {}
    for row in records:
        name = "tcp/" + row["name"]
        if row["name"] == "throttle":
            name += "/warm" if row["phase"] else "/cold"
        cost = quote(row["bytes"], row["gets"], 0, row["entity"])
        require(result.setdefault(name, cost) == cost, "order-dependent traffic")
    require(len(records) == 44 and len(result) == 12, "missing TCP scenario")
    return result


def provider(rows):
    result = {}
    for name, restore, pin, probe in [
        ("G1 cold", "file1", "cold1", "probe1"),
        ("G1 warm", "file1", "warm1", None),
        ("G2 delta", "file2", "delta2", "probe2"),
        ("G2 held 4 MiB", "file2", None, None),
        ("G2 held 64 KiB", "split2", None, None),
        ("G2 warm 4 MiB", "file2", "warm2", None),
        ("G2 warm 64 KiB", "split2", "warm2", None),
        ("G2 warm clip", "stream2", "warm2", None),
    ]:
        read = rows[restore]
        gets, body = read["requests"], read["received_bytes"]
        if pin:
            gets += rows[pin]["downloads"] + rows[pin]["ref_gets"]
            body += rows[pin]["downloaded_bytes"]
        if probe:
            gets += rows[probe]["requests"]
            body += rows[probe]["body_bytes"]
        result[name] = quote(read["length"], gets, 0, body)
    commit = rows["advance2"]
    result["G2 commit"] = quote(
        rows["file2"]["length"], commit["immutable_gets"] + commit["ref_gets"],
        commit["immutable_puts"] + commit["ref_updates"],
        commit["verified_bytes"] + 128 * commit["ref_gets"])
    return result


def calculate():
    replay, summary = [pinned((DATA / k).read_bytes(), digest) for k, digest in INPUTS.items()]
    records, lookups = audit(gzip.decompress(replay).decode("utf-8"))
    require(len(lookups) == 16, "lookup matrix")
    capture = json.loads(summary)
    decision(capture)
    left, right = [provider(capture["lanes"][key]["rows"]) for key in ("seaweedfs", "miniflare")]
    require(left == right, "provider traffic differs")
    return dict(inputs=INPUTS, prices_cents=CENTS, tcp=tcp(records), providers=left)


if __name__ == "__main__":
    print(json.dumps(calculate(), indent=2, sort_keys=True))
