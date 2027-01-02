"""Independent counts, synthetic source bytes and transport bounds for REPO-REMOTE-006."""
from hashlib import sha256
from pathlib import Path
import re
import struct

EXPERIMENT = "REPO-REMOTE-006"
LANES = ("seaweedfs", "miniflare")
PREFIX = 512 << 10
LIMIT = 4 << 20
SMALL = 64 << 10
OUTPUTS = ("file1", "stream1", "file2", "stream2", "split2")

# Only these words and unsigned integers can cross from child results into
# the observations. Signed commands and replies live on a separate path.
PUBLISH = "immutable_gets immutable_puts ref_gets ref_creates ref_updates created verified_bytes elapsed_us"
PIN = "hits downloads ref_gets downloaded_bytes index_bytes elapsed_us"
REJECT = "ref_gets elapsed_us"
PROBE = "requests status body_bytes elapsed_us"
RESTORE = ("offset length occurrences frames packs intervals requests received_bytes proof_bytes "
           "peak overlap_mask first_write_us elapsed_us")
FIELDS = {
    "runtime": "major minor patch",
    "publish1": PUBLISH, "replay1": PUBLISH, "advance2": PUBLISH,
    "cold1": PIN, "warm1": PIN, "delta2": PIN, "warm2": PIN,
    "staleWriter": REJECT, "stalePin": REJECT, "wrongHead": REJECT,
    "race": "immutable_gets immutable_puts ref_gets ref_updates inventory_bytes elapsed_us",
    "probe1": PROBE, "probe2": PROBE, "wrongVersion": PROBE,
    "fixture": "first_bytes second_bytes original_frames added_frames shared_frames split original_pack added_pack shared_metadata",
    **dict.fromkeys(OUTPUTS, RESTORE),
}
GRANTS = dict(immutable_gets=39, immutable_puts=21, ref_gets=19, ref_creates=1, ref_updates=2)


def require(ok):
    if not ok:
        raise ValueError("Invalid trial data")


def redacted(text):
    require(not re.search(r"(?i)https?://|x-amz-|etag|authorization|signature|secret|token|password|"
                          r"credential|127[.]0[.]0[.]1|aws4[-_]", text))


def payloads():
    def blocks(start, size):
        return b"".join(sha256(struct.pack("<Q", n)).digest()
                         for n in range(start, start + (size + 31) // 32))[:size]

    first = blocks(0, PREFIX + 77)
    second = first[:PREFIX] + blocks((1 << 32) + PREFIX // 32, (384 << 10) + 31)
    return first, second


def parse_row(rows, columns):
    name, *values = columns
    require(name in FIELDS and name not in rows)
    fields = FIELDS[name].split()
    require(len(values) == len(fields))
    require(all(v.isascii() and v.isdecimal() and len(v) <= 10 for v in values))
    rows[name] = dict(zip(fields, map(int, values), strict=True))


def audit(rows, grants):
    require(set(rows) == set(FIELDS) and grants == GRANTS)
    for name, row in rows.items():
        require(set(row) == set(FIELDS[name].split()))
        require(all(type(v) is int and 0 <= v < (1 << 31) for v in row.values()))
        if "elapsed_us" in row:
            require(0 < row["elapsed_us"] <= 150_000_000)
    require(rows["runtime"]["major"] == 10)
    a, b = PREFIX + 77, PREFIX + (384 << 10) + 31
    f = rows["fixture"]
    split = f["split"]
    require(f["first_bytes"] == a and f["second_bytes"] == b and 50_013 < split <= PREFIX)
    require(0 < f["shared_frames"] < f["original_frames"] and f["added_frames"] > 0)
    require(f["original_pack"] == 168 + a + 60 * f["original_frames"])
    require(f["added_pack"] == 168 + b - split + 60 * f["added_frames"])
    require(f["shared_metadata"] > 0)

    def counters(name, *expected):
        fields = FIELDS[name].split()
        require(tuple(rows[name][k] for k in fields[:len(expected)]) == expected)

    counters("publish1", 6, 6, 2, 1, 0, 6)
    counters("replay1", 6, 0, 2, 0, 0, 0)
    counters("race", 6, 6, 2, 1)
    counters("advance2", 9, 9, 2, 0, 1, 6)
    for name in ("staleWriter", "stalePin", "wrongHead"):
        counters(name, 1)
    one = rows["publish1"]["verified_bytes"]
    two = rows["advance2"]["verified_bytes"]
    require(one == rows["replay1"]["verified_bytes"] == rows["race"]["inventory_bytes"] and
            one > f["original_pack"])
    counters("cold1", 0, 5, 2, one - f["original_pack"] + 256)
    counters("warm1", 5, 0, 2, 256, 0)
    counters("delta2", 2, 5, 2, two - f["original_pack"] - f["added_pack"] - f["shared_metadata"] + 256)
    counters("warm2", 7, 0, 2, 256, 0)
    for name in ("cold1", "delta2"):
        require(0 < rows[name]["index_bytes"] < rows[name]["downloaded_bytes"] - 256)
    counters("probe1", 1, 206, 1)
    counters("probe2", 1, 206, 1)
    counters("wrongVersion", 1, 412, 0)

    def calls(length, limit):
        return (length + limit - 1) // limit

    counters("stream1", 13_003, 121_003)
    counters("stream2", split - 50_013, 159_734)
    fa, fb = f["original_frames"], f["shared_frames"] + f["added_frames"]
    counters("file1", 0, a, fa, fa, 1, 1, 1, a)
    counters("file2", 0, b, fb, fb, 2, 2, 2, b)
    counters("split2", 0, b, fb, fb, 2, 2, calls(split, SMALL) + calls(b - split, SMALL), b)
    for name in OUTPUTS:
        row = rows[name]
        count = int(name[-1])
        limit = SMALL if name == "split2" else LIMIT
        require(row["packs"] == row["intervals"] == count)
        require(1 <= row["peak"] <= min(2, count) and row["proof_bytes"] == 0)
        require(row["frames"] == row["occurrences"] and row["frames"] >= count)
        require(row["length"] <= row["received_bytes"] <= (a if count == 1 else b))
        minimum = calls(row["received_bytes"], limit)
        require(minimum <= row["requests"] <= minimum + count - 1 and row["requests"] >= count)
        require(row["overlap_mask"] < 1 << row["requests"])
        require((row["overlap_mask"] != 0) == (row["peak"] == 2))
        require((row["first_write_us"] > 0) == name.startswith("stream"))
        require(row["first_write_us"] <= row["elapsed_us"])


def files(work: Path, rows):
    """The C# program never receives the expected outputs from this oracle."""
    first, second = payloads()
    require({p.name for p in work.iterdir()} == {"cache"} | {f"{name}.bin" for name in OUTPUTS})
    cache = work / "cache"
    require(not any(cache.rglob("*.pack")))
    # Under the fixture budget both closures remain on disk. Check the
    # actual immutable inventory independently of the grants and C# sums.
    index = total = 0
    for suffix in ("gic", "gix", "gen", "root", "csm"):
        objects = list(cache.rglob(f"*.{suffix}"))
        require(len(objects) == 2)
        size = sum(obj.stat().st_size for obj in objects)
        total += size
        if suffix in ("gic", "gix"):
            index += size
    require(index == rows["cold1"]["index_bytes"] + rows["delta2"]["index_bytes"])
    require(total == rows["cold1"]["downloaded_bytes"] + rows["delta2"]["downloaded_bytes"] - 512)
    for name in OUTPUTS:
        row = rows[name]
        expected = first if name.endswith("1") else second
        left, size = row["offset"], row["length"]
        with (work / f"{name}.bin").open("rb") as source:
            require(source.read(size + 1) == expected[left:left + size])


def compare(lanes):
    require(set(lanes) == set(LANES))
    control = None
    for name in LANES:
        lane = lanes[name]
        require(lane["passed"] is True and "failure" not in lane)
        audit(lane["rows"], lane["grants"])
        volatile = ("elapsed_us", "first_write_us", "peak", "overlap_mask")
        snapshot = {key: {k: v for k, v in row.items() if k not in volatile}
                    for key, row in lane["rows"].items()}
        require(control is None or control == snapshot)
        control = snapshot


def decision(record):
    from datetime import datetime
    started = datetime.fromisoformat(record["started_utc"])
    commit = record["commit"]
    require(re.fullmatch(r"[a-f0-9]{40}", commit) is not None)
    require(record["experiment_id"] == EXPERIMENT and record["issues"] == [13, 148])
    require(record["dirty_tree"] is False and record["development_only"] is False and record["passed"] is True)
    env = record["environment"]
    require(env["mode"] == "Release JIT" and env["dotnet_processors"] == 2)
    require((env["seaweedfs"], env["miniflare"], env["workerd"], env["botocore"]) ==
            ("4.60", "5.20261217.1", "1.20261217.1", "1.45.11"))
    prefix = f"{EXPERIMENT}/RUN-{started:%Y%m%d}-"
    require(re.fullmatch(prefix + r"(?!000)[0-9]{3}-" + commit[:7] + r"-linux-x64", record["run_id"]) is not None)
    require(set(record["assemblies_sha256"]) == {
        "ChunkShift.Repository.RemoteLab.dll", "ChunkShift.Repository.dll", "ChunkShift.dll"})
    for digest in (record["definition_sha256"], record["providers_sha256"], *record["assemblies_sha256"].values()):
        require(re.fullmatch(r"[a-f0-9]{64}", digest) is not None)
    require(record["workload"] == {
        "id": "local-remote-commit-v2", "request_bytes": LIMIT, "parallelism": 2, "split_endpoint_bytes": SMALL,
        "metadata_bytes": 8 << 20, "metadata_files": 16, "max_pins": 2,
        "content_sha256": [sha256(data).hexdigest() for data in payloads()],
    })
    compare(record["lanes"])


if __name__ == "__main__":
    import json
    import sys
    try:
        require(len(sys.argv) == 2)
        text = Path(sys.argv[1]).read_text(encoding="utf-8")
        redacted(text)
        decision(json.loads(text))
    except Exception:
        sys.exit("Decision record rejected")
    print("Both providers passed the recorded controls")
