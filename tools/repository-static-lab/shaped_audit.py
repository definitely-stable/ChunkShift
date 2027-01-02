"""Replay nginx traffic and shared-link service independently of the relay."""

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from functools import cache
from hashlib import sha256
import json
from pathlib import Path
import re
import struct
import sys

from audit import client, intervals, logical, require, shape


payload_bytes = cache(logical)
# The first acquisition recorded UTC through the audit but sampled its
# monotonic counter before it. No other run can omit the later sample.
ORIGINAL = "867a44996af2b2221cf04b9acf8d326c03281b5b305441e0868a489ebebb1df0"


def reference():
    raw = (Path(__file__).resolve().parents[2] /
           "docs/research/results/data/REPO-REMOTE-009-20270101-001/run-002.json").read_bytes()
    require(sha256(raw).hexdigest() == "8b9a3c4880057e14c01b7e0195c5243811735a414c4fc44227fd1cc5700e5f88",
            "different 009 baseline")
    return json.loads(raw)


def pack_bytes(fixture, payload):
    # The unrequested 64-byte header is only a placeholder for physical offsets.
    image = bytearray(64)
    position = 0
    for i, size in enumerate(fixture["lengths"], 1):
        image += payload[position:position + size]
        image += i.to_bytes(4, "little") + bytes(8188)
        position += size
    return image


def pack_body(row, image, length):
    parts = intervals(row)
    require(all(64 <= lo <= hi < len(image) for lo, hi in parts), "interval outside raw body")
    if len(parts) == 1:
        lo, hi = parts[0]
        require(row["span"] == f"bytes {lo}-{hi}/{length}" and row["content"] == "application/octet-stream",
                "single headers")
        return image[lo:hi + 1]
    match = re.fullmatch(r"multipart/byteranges; boundary=([0-9]{20})", row["content"])
    require(match and not row["span"], "multipart headers")
    marker = b"\r\n--" + match[1].encode("ascii")
    body = bytearray()
    for lo, hi in parts:
        body += marker + b"\r\nContent-Type: application/octet-stream\r\n"
        body += f"Content-Range: bytes {lo}-{hi}/{length}\r\n\r\n".encode("ascii")
        body += image[lo:hi + 1]
    return body + marker + b"--\r\n"


def streams(rows, relay=False):
    """Match per-connection order even when two origin responses complete out of order."""
    groups = defaultdict(list)
    for r in rows:
        number = r["connection"]
        require(type(number) is int and number >= 0, "bad connection")
        key = r["key"] if relay else Path(r["key"]).suffix
        condition = bool(r["match"]) if relay else r["conditional"]
        groups[number].append((key, r["ranges"], condition, r["code"], r["size"], r["content"].split(";")[0]))
    return Counter(map(tuple, groups.values()))


def service(row):
    gets = row["gets"]
    remaining = [g["size"] for g in gets]
    last = [g["headers"] for g in gets]
    sends = [[] for _ in gets]
    prior_ready = prior_end = row["start"]
    for charge in row["charges"]:
        require(len(charge) == 6 and all(type(n) is int for n in charge), "charge fields")
        i, size, ready, begin, write, end = charge
        require(0 <= i < len(gets) and size == min(32768, remaining[i]) and size > 0, "body accounting")
        require(last[i] <= ready <= begin and prior_ready <= ready and prior_end <= begin and
                begin < write <= end <= row["end"], "out-of-order or overlapping service")
        require((write - begin) * 8388608 >= size * 10**9, "shared rate exceeded")
        remaining[i] -= size
        sends[i].append(write)
        prior_ready, prior_end, last[i] = ready, end, end
    require(not any(remaining), "missing service")
    return last, sends


def timeline(row, count, peak):
    gets = row["gets"]
    last, sends = service(row)
    previous = row["start"]
    for i, g in enumerate(gets):
        arrival = g["arrival"]
        require(all(type(g[k]) is int for k in ("arrival", "forward", "headers", "size", "code"))
                and previous <= arrival and arrival + 20_000_000 <= g["forward"] <= g["headers"] < last[i],
                "request chronology or insufficient GET delay")
        previous = arrival
        for other in range(i):
            if last[other] > arrival:
                require(g["key"] == gets[other]["key"] == ".pack" and
                        g["connection"] != gets[other]["connection"], "overlapping serial requests")
    for start, read in zip((7, 9 + count), row["client"]["reads"], strict=True):
        indices = range(start, start + count)
        active = max(sum(last[j] > gets[i]["arrival"] for j in range(start, i + 1)) for i in indices)
        require(active == peak, "wrong simultaneous GET count")
        first, longest, elapsed = (read[k] for k in ("firstVerifiedTicks", "longestWaitTicks", "restoreTicks"))
        require(all(type(n) is int for n in (first, longest, elapsed)) and
                0 < first <= longest <= elapsed, "invalid reader intervals")
        # The reader buffers one complete response before checking its first key.
        # The reader starts before the first pack GET. Allow one 100 ns tick of truncation.
        arrival = gets[start]["arrival"]
        require(100 * (first + 1) >= min(sends[i][-1] for i in indices) - arrival and
                100 * (elapsed + 1) >= max(sends[i][-1] for i in indices) - arrival, "impossible progress")
        limit = gets[start + count]["arrival"] if start + count < len(gets) else row["end"]
        require(elapsed * 100 <= limit - sends[start - 1][-1] and
                (first == longest or first + longest <= elapsed + 1), "reader exceeds its own pass")


def check(data):
    base = reference()
    fixture = data["fixture"]
    revision = data["revision"]
    require(re.fullmatch("[a-f0-9]{40}", revision) and
            re.fullmatch(r"REPO-REMOTE-014/RUN-\d{8}-\d{3}-" + revision[:7] + "-linux-x64", data["run"])
            and data["dirty"] is False and data["issues"] == [13, 148], "bad source")
    require((data["delayNs"], data["bodyRate"], data["quantum"]) == (20_000_000, 8388608, 32768)
            and data["machine"] == "x86_64" and data["version"] == base["version"]
            and data["nginx"] == base["nginx"], "wrong backend or policy")
    require({"SHAPED.md", "Program.cs", "shaped.py", "shaped_audit.py", "origin.py", "audit.py",
             "run.py", "ChunkShift.Repository.StaticLab.csproj", "ChunkShift.Repository.PackLab.dll",
             "ChunkShift.Repository.dll", "ChunkShift.dll"} <= {Path(p).name for p in data["inputs"]}
            and all(re.fullmatch("[a-f0-9]{64}", s) for s in data["inputs"].values()), "input pins")
    require([c["mode"] for c in data["cells"]] ==
            ["singles", "join", "multipart", "multipart", "join", "singles"], "incomplete or reordered screen")
    require(re.fullmatch("[a-f0-9]{64}", fixture["head"]) and
            fixture == dict(base["fixture"], head=fixture["head"]), "different corpus")
    prefix = struct.pack("<8sHH4xQ8x", b"CSREF001", 1, 96, 1)
    head = prefix + sha256(b"main").digest() + bytes.fromhex(fixture["head"])
    require(sha256(head + sha256(head).digest()).hexdigest() == data["metadata"][".head"], "different ref")
    frames = shape(fixture)
    payload = payload_bytes()
    digest = sha256(payload).hexdigest()
    image = pack_bytes(fixture, payload)
    meta = [".head", ".gen", ".root", ".gic", ".gix", ".csm", ".head"]
    sizes = {Path(r["key"]).suffix: r["size"] for r in base["cells"][0]["direct"][:7]}
    require(set(data["metadata"]) == set(sizes), "metadata inventory")
    tags = {}
    seen = set()
    offset = previous = 0
    for row in data["cells"]:
        mode, reader, gets = row["mode"], row["client"], row["gets"]
        count = {"singles": 29, "join": 1, "multipart": 4}[mode]
        peak = min(2, count)
        expect = meta + [".pack"] * count + [".head"] * 2 + [".pack"] * count
        require([g["key"] for g in gets] == expect and type(reader["PeakConcurrency"]) is int and
                reader["PeakConcurrency"] == peak, "unexpected access")
        require(all(type(n) is int for n in (row["start"], row["end"], data["elapsedNs"])) and
                previous <= row["start"] < row["end"] <= min(90_000_000_000, data["elapsedNs"])
                and data["elapsedNs"] <= 100_000_000_000 and
                row["end"] - row["start"] <= 40_000_000_000, "client overlap or timeout")
        previous = row["end"]
        calls = data["origin"][offset:offset + len(expect)]
        offset += len(expect)
        connections = {r["connection"] for r in calls}
        require(not seen.intersection(connections) and streams(calls) == streams(gets, True), "origin disagreement")
        seen.update(connections)
        client("origin", mode, fixture, frames, digest, reader, calls, False)
        require(row["files"] == [digest, digest], "wrong files")
        for g in gets:
            key, tag = g["key"], g["tag"]
            require(re.fullmatch("[a-f0-9]{64}", tag) and tags.setdefault(key, tag) == tag
                    and g["match"] in ("", tag), "validator mismatch")
            if key == ".pack":
                body = pack_body(g, image, fixture["physical"])
                require(len(body) == g["size"] and sha256(body).hexdigest() == g["body"], "pack response")
            else:
                require(g["content"] == "application/octet-stream" and not g["span"] and
                        g["size"] == sizes[key] and g["body"] == data["metadata"][key] and
                        re.fullmatch("[a-f0-9]{64}", g["body"]), "metadata response")
        timeline(row, count, peak)
    require(offset == len(data["origin"]), "extra origin traffic")


def acquisition(data, original=False):
    start, end = (datetime.fromisoformat(data[k]) for k in ("started", "ended"))
    require(start.tzinfo == end.tzinfo == timezone.utc and
            timedelta() < end - start <= timedelta(seconds=100) and
            data["run"].startswith(f"REPO-REMOTE-014/RUN-{start:%Y%m%d}-"), "bad run dates")
    if not original:
        audited = data.get("auditedNs")
        require(type(audited) is int and data["elapsedNs"] <= audited <= 100_000_000_000,
                "missing audit clock or timeout")


def replay(path):
    raw = path.read_bytes()
    data = json.loads(raw)
    require(data.get("complete") is True, "incomplete run")
    acquisition(data, sha256(raw).hexdigest() == ORIGINAL)
    check(data)
    print("cell mode pass packGETs packBodyBytes firstVerifiedTicks longestWaitTicks restoreTicks")
    for i, row in enumerate(data["cells"]):
        for phase, read in zip(("cold", "warm"), row["client"]["reads"], strict=True):
            print(i, row["mode"], phase, read["requests"], read["received"], read["firstVerifiedTicks"],
                  read["longestWaitTicks"], read["restoreTicks"])


if __name__ == "__main__":
    replay(Path(sys.argv[1]))
