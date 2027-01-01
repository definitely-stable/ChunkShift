"""Independent byte, request and cache checks for the retained static distribution screen."""

from collections import Counter
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
import sys


def require(ok, message):
    if not ok:
        raise ValueError(message)


def cells():
    return [("origin", mode) for mode in ("singles", "join", "multipart")] + [
        ("limited", "multipart"), ("edge", "multipart"), ("edge", "join")]


def logical():
    size = 2 * 1024**2 + 77
    return b"".join(sha256(i.to_bytes(8, "little")).digest()
                    for i in range((size + 31) // 32))[:size]


def shape(fixture):
    size, lengths = fixture["bytes"], fixture["lengths"]
    require(size == (2 << 20) + 77 and fixture["gap"] == 8192, "wrong corpus")
    require(8 < len(lengths) <= 512 and all(type(n) is int and n > 0 for n in lengths)
            and sum(lengths) == size, "chunk lengths")
    pos, out = 64, []
    for n in lengths:
        out.append((pos, pos + n - 1))
        pos += n + 8192
    require(fixture["physical"] == pos + 120 * len(lengths) + 104, "pack extent")
    return out


def metadata(rows):
    meta = [r for r in rows if not r["key"].endswith(".pack")]
    types = [Path(r["key"]).suffix for r in meta]
    require(Counter(types) == Counter([".head"] * 4 + [".gen", ".root", ".gic", ".gix", ".csm"]),
            "metadata inventory")
    require(types[0] == ".head" and types[-3:] == [".head"] * 3, "ref admissions")
    require(all(r["code"] == 200 and r["ranges"] in ("-", "") and r["size"] > 0 for r in meta),
            "metadata GET")
    require(all(r["size"] == 128 and r["cache"] in ("-", "") for r in meta if r["key"].endswith(".head")),
            "mutable ref may not be cached")
    return sum(r["size"] for r in meta[:-2])


def nginx_body(parts, length):
    """nginx 1.26.3 on 64-bit Linux uses a 20-digit decimal MIME boundary."""
    boundary = "0" * 20
    suffix = f"\r\n--{boundary}--\r\n"
    return len(suffix) + sum(
        b - a + 1 + len(f"\r\n--{boundary}\r\nContent-Type: application/octet-stream\r\n"
                        f"Content-Range: bytes {a}-{b}/{length}\r\n\r\n")
        for a, b in parts)


def intervals(row):
    value = row["ranges"]
    require(re.fullmatch(r"bytes=\d+-\d+(?:, *\d+-\d+){0,7}", value) is not None, "invalid Range")
    return [tuple(map(int, item.split("-"))) for item in value[6:].split(",")]


def audit(data, *, rejected=False):
    require(re.fullmatch("[a-f0-9]{40}", data["revision"]) and
            re.fullmatch(r"REPO-REMOTE-009/RUN-\d{8}-\d{3}-" + data["revision"][:7] + "-linux-x64",
                         data["run"]), "bad revision or run")
    require(data["machine"] == "x86_64" and data["version"].startswith("nginx version: nginx/")
            and len(data["inputs"]) == 8 and
            all(re.fullmatch("[a-f0-9]{64}", s) for s in [data["nginx"], *data["inputs"].values()]),
            "missing pins")
    jobs = data["cells"]
    expected = cells()[:-1] if rejected else cells()
    require([(cell["service"], cell["mode"]) for cell in jobs] == expected, "incomplete matrix")
    fixture = data["fixture"]
    require(re.fullmatch("[0-9a-f]{64}", fixture["head"]), "missing trusted head")
    frames = shape(fixture)
    digest = sha256(logical()).hexdigest()
    for item in jobs:
        verify_case(item, fixture, frames, digest, rejected)


def verify_case(item, fixture, frames, digest, rejected):
    service, mode, reader = item["service"], item["mode"], item["client"]
    require(item["elapsedNs"] > 0, "client duration")
    calls = item["direct"]
    edge = service == "edge"
    count = 9 + sum(r["requests"] for r in reader["reads"])
    first, rest = calls[:count], calls[count:]
    client(service, mode, fixture, frames, digest, reader, first, False)
    if edge:
        if rejected:
            require(not rest and "restart" not in item and
                    reader["reads"][0]["MultipartAvailable"] is False, "lost original rejection")
        else:
            client(service, "multipart", fixture, frames, digest, item["restart"], rest, True)
        back = item["origin"]
        # Immutable keys reach the origin only on initial fills. Two full
        # admissions per reader each cost a pair of mutable ref GETs.
        require(Counter((r["key"], r["size"]) for r in back if not r["key"].endswith(".pack")) ==
                Counter((r["key"], r["size"]) for r in calls
                        if not r["key"].endswith(".pack") and r["cache"] != "HIT"),
                "mutable/immutable traffic mismatch")
        if not rejected:
            require(len(back) >= 4 and all(r["key"].endswith(".head") and r["size"] == 128
                                           for r in back[-4:]), "restart admission")
            back = back[:-4]
        require(all(r["method"] == "GET" and r["ranges"] in ("", "-") and r["code"] == 200
                    for r in item["origin"]) and metadata(back) == metadata(first), "edge origin traffic")
        packs = [r["size"] for r in back if r["key"].endswith(".pack")]
        require(packs == [fixture["physical"]], "expected one full immutable fill")
    else:
        require(not rest and "restart" not in item and "origin" not in item, "unexpected requests")


def client(service, mode, fixture, frames, digest, reader, calls, warm):
    require(reader["mode"] == mode and len(reader["reads"]) == 2 and
            1 <= reader["PeakConcurrency"] <= 2, "client envelope")
    cold_edge = service == "edge" and mode == "multipart" and not warm
    whole = [(frames[0][0], frames[-1][1])]
    require(all(r["method"] == "GET" for r in calls), "unexpected client method")
    cold = metadata(calls)
    require(len({r["key"] for r in calls}) == 7, "object inventory")
    for r in calls:
        if not r["key"].endswith(".pack"):
            expected = ("HIT" if warm else "MISS") if service == "edge" else ""
            if not r["key"].endswith(".head"):
                require(r["cache"] == expected, "metadata cache traffic")
    target = whole if mode == "join" else frames
    size = sum(b - a + 1 for a, b in target)
    rows = [r for r in calls if r["key"].endswith(".pack")]
    multi = mode == "multipart" and service != "limited" and not cold_edge
    for index, read in enumerate(reader["reads"]):
        batch, rows = rows[:read["requests"]], rows[read["requests"]:]
        require(read["digest"] == digest and read["OutputBytes"] == fixture["bytes"] and
                read["Fetched"] == size and read["Occurrences"] == len(frames) and
                read["Ranges"] == len(target), "logical restore")
        require((read["CacheHits"], read["ImmutableDownloads"], read["MetadataBytesDownloaded"])
                == ((0, 5, cold) if not index else (5, 0, 256)), "pin accounting")
        require(read["MultipartAvailable"] is (multi if mode == "multipart" else None), "capability")
        ok = [r for r in batch if r["code"] == 206]
        # One validator discovery per pin/pack with up to two concurrent
        # initial requests. Log timestamps reflect completion order.
        require(all(type(r["conditional"]) is bool for r in batch) and
                1 <= sum(not r["conditional"] for r in batch) <= 2, "validator coverage")
        if service != "edge":
            require(all(r["cache"] in ("-", "") for r in batch), "unexpected proxy")
        if not (cold_edge and index == 0):
            require(len(ok) == ((len(frames) + 7) // 8 if multi else len(target)), "request shape")
        else:
            require(all(len(intervals(r)) == 1 or r["cache"] == "HIT" for r in ok),
                    "only overlapping successful cache hits can finish multipart")
        failures = [r for r in batch if r["code"] != 206]
        if service == "limited" and index == 0:
            require(1 <= len(failures) <= 2, "expected bounded initial fallback")
            for r in failures:
                require(r["code"] == 200 and 0 <= r["size"] <= fixture["physical"]
                        and len(intervals(r)) > 1, "unexpected capability reply")
        elif cold_edge and index == 0:
            require(len(failures) == 1 and failures[0]["cache"] == "MISS" and failures[0]["code"] == 200
                    and 0 <= failures[0]["size"] <= fixture["physical"]
                    and intervals(failures[0]) in [frames[k:k+8] for k in (0, 8)],
                    "cold proxy does not match the recorded counterexample")
        else:
            require(not failures, "unexpected fallback")
        require(sorted(pair for r in ok for pair in intervals(r)) == target, "missing or extra range")
        if failures:
            probes = [tuple(intervals(r)) for r in failures]
            require(len(set(probes)) == len(probes) and
                    all(list(p) in (frames[:8], frames[8:16]) for p in probes),
                    "unexpected capability probe")
        for r in ok:
            parts = intervals(r)
            raw = sum(b - a + 1 for a, b in parts)
            if len(parts) == 1:
                require(r["content"] == "application/octet-stream" and raw == r["size"], "single response")
            else:
                require((multi or cold_edge and not index) and r["content"] == "multipart/byteranges" and
                        raw < r["size"] <= raw + 2124 * len(parts) + 78, "multipart response")
                require(parts in [frames[k:k+8] for k in range(0, len(frames), 8)] and
                        r["size"] == nginx_body(parts, fixture["physical"]), "multipart framing")
        require(sum(r["size"] for r in ok) == read["received"], "client byte ledger")
        if service == "edge":
            require(sum(r["cache"] == "MISS" for r in batch) == (0 if warm or index else 1)
                    and all(r["cache"] in ("MISS", "HIT") for r in batch), "edge reuse")
            if warm:
                require(all(r["cache"] == "HIT" for r in calls if not r["key"].endswith(".head")),
                        "fresh reader bypassed cached immutable data")
    require(not rows, "unreported requests")


def replay(path):
    data = json.loads(path.read_bytes())
    require(data.get("complete") is True and
            datetime.fromisoformat(data["ended"]) >= datetime.fromisoformat(data["started"]), "incomplete run")
    audit(data)
    for item in data["cells"]:
        print(item["service"], item["mode"], [(r["requests"], r["received"])
                                              for r in item["client"]["reads"]])


if __name__ == "__main__":
    replay(Path(sys.argv[1]))
