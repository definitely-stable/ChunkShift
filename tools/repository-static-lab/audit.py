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
        ("limited", "multipart"), ("edge", "multipart")]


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
    require(all(r["code"] == 200 and r["ranges"] == "-" and r["size"] > 0 for r in meta),
            "metadata GET")
    require(all(r["size"] == 128 and r["cache"] == "-" for r in meta if r["key"].endswith(".head")),
            "mutable ref may not be cached")
    return sum(r["size"] for r in meta[:-2])


def intervals(row):
    value = row["ranges"]
    require(re.fullmatch(r"bytes=\d+-\d+(?:, *\d+-\d+){0,7}", value) is not None, "invalid Range")
    return [tuple(map(int, item.split("-"))) for item in value[6:].split(",")]


def audit(data):
    require(re.fullmatch("[a-f0-9]{40}", data["revision"]) and
            re.fullmatch(r"REPO-REMOTE-009/RUN-\d{8}-\d{3}-" + data["revision"][:7] + "-linux-x64",
                         data["run"]), "bad revision or run")
    require(data["machine"] == "x86_64" and data["version"].startswith("nginx version: nginx/")
            and len(data["inputs"]) == 8 and
            all(re.fullmatch("[a-f0-9]{64}", s) for s in [data["nginx"], *data["inputs"].values()]),
            "missing pins")
    jobs = data["cells"]
    require([(cell["service"], cell["mode"]) for cell in jobs] == cells(), "incomplete matrix")
    fixture = data["fixture"]
    frames = shape(fixture)
    digest = sha256(logical()).hexdigest()
    whole = [(frames[0][0], frames[-1][1])]
    for item in jobs:
        service, mode, reader = item["service"], item["mode"], item["client"]
        require(reader["mode"] == mode and len(reader["reads"]) == 2 and
                1 <= reader["PeakConcurrency"] <= 2 and item["elapsedNs"] > 0, "client envelope")
        calls = item["direct"]
        require(all(r["method"] == "GET" for r in calls), "unexpected client method")
        cold = metadata(calls)
        target = whole if mode == "join" else frames
        size = sum(b - a + 1 for a, b in target)
        rows = [r for r in calls if r["key"].endswith(".pack")]
        multi = mode == "multipart" and service != "limited"
        for index, read in enumerate(reader["reads"]):
            batch, rows = rows[:read["requests"]], rows[read["requests"]:]
            require(read["digest"] == digest and read["OutputBytes"] == fixture["bytes"] and
                    read["Fetched"] == size and read["Occurrences"] == len(frames) and
                    read["Ranges"] == len(target), "logical restore")
            require((read["CacheHits"], read["ImmutableDownloads"], read["MetadataBytesDownloaded"])
                    == ((0, 5, cold) if not index else (5, 0, 256)), "pin accounting")
            require(read["MultipartAvailable"] is (multi if mode == "multipart" else None), "capability")
            ok = [r for r in batch if r["code"] == 206]
            require(len(ok) == ((len(frames) + 7) // 8 if multi else len(target)), "request shape")
            failures = [r for r in batch if r["code"] != 206]
            if service == "limited" and index == 0:
                require(1 <= len(failures) <= 2, "expected bounded initial fallback")
                for r in failures:
                    require(r["code"] == 200 and 0 <= r["size"] <= fixture["physical"]
                            and len(intervals(r)) > 1, "unexpected capability reply")
            else:
                require(not failures, "unexpected fallback")
            require(sorted(pair for r in ok for pair in intervals(r)) == target, "missing or extra range")
            for r in ok:
                parts = intervals(r)
                raw = sum(b - a + 1 for a, b in parts)
                if len(parts) == 1:
                    require(r["content"] == "application/octet-stream" and raw == r["size"], "single response")
                else:
                    require(multi and r["content"] == "multipart/byteranges" and
                            raw < r["size"] <= raw + 2124 * len(parts) + 78, "multipart response")
            require(sum(r["size"] for r in ok) == read["received"], "client byte ledger")
            if service == "edge":
                require(sum(r["cache"] == "MISS" for r in ok) == (0 if index else 1)
                        and all(r["cache"] in ("MISS", "HIT") for r in ok), "edge reuse")
        require(not rows, "unreported requests")
        if service == "edge":
            back = item["origin"]
            require(all(r["method"] == "GET" and r["ranges"] == "-" and r["code"] == 200 for r in back)
                    and metadata(back) == cold, "edge origin traffic")
            packs = [r["size"] for r in back if r["key"].endswith(".pack")]
            require(packs == [fixture["physical"]], "expected one full immutable fill")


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
