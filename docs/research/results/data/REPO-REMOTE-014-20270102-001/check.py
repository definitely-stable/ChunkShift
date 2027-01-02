"""REPO-REMOTE-014 offline check. Python 3.10+, no lab, binaries or network."""
import argparse
from datetime import datetime, timezone
from functools import cache
from hashlib import sha256
import json
from pathlib import Path
from struct import pack

# Full commit, original capture SHA-256, canonical 13-entry source and binary inventory.
RUNS = {
    "001": ("da71e93c6bd9fda4d0c2e93785f21cf836da1dc2",
            "867a44996af2b2221cf04b9acf8d326c03281b5b305441e0868a489ebebb1df0",
            "dba566d5b487c115dd1a3a97a03f32fc8bd3c8fcc375a5f93002b22fcdaeb9a4"),
    "002": ("eb7968fefb4a2cd59b89a063eb5bd8ac3978643c",
            "9fcaa36481ee29fe6e888a8dd0e742c03cc52d2018bddeb12d388ee6a1b6aeb6",
            "8832b0738b07407b542b7ddcaaed11fd0493f624bc94115fdbd87651918dbf22"),
}
# Geometry from REPO-REMOTE-009/002.
LENGTHS = [151071, 87658, 121224, 76346, 26475, 115751, 72166, 110054, 23002, 61347,
           88013, 19559, 66079, 84286, 68481, 26146, 39268, 136025, 89898, 19649,
           76352, 49165, 53458, 88512, 82460, 93257, 94635, 65590, 11302]
META = {".head": 128, ".gen": 192, ".root": 252, ".gic": 208, ".gix": 3768, ".csm": 1474}
ORDER = "singles join multipart multipart join singles".split()
RAW, SIZE, GAP = 2097229, 2338445, 8192
NS, RATE, Q = 10**9, 8 << 20, 32 << 10
TYPE = "application/octet-stream"


def need(ok, what):
    if not ok:
        raise ValueError(what)


def delay(n):
    return (n * NS + RATE - 1) // RATE


def bodies(frames, data, mode, headers, requests):
    groups = {"singles": [[x] for x in frames], "join": [[(64, frames[-1][1])]],
              "multipart": [frames[i:i+8] for i in range(0, 29, 8)]}
    # nginx boundary order follows these logs. Workers can swap groups.

    def formatted(group):
        return "bytes=" + ", ".join(f"{a}-{b}" for a, b in group)

    order = [g["ranges"] for g in requests[:len(groups[mode])]]
    for group in sorted(groups[mode], key=lambda x: order.index(formatted(x))):
        name = formatted(group)
        if len(group) == 1:
            a, b = group[0]
            yield name, TYPE, f"bytes {a}-{b}/{SIZE}", data[a:b+1]
        else:
            tag = f"{next(headers):020d}"
            body = bytearray()
            for a, b in group:
                body.extend((f"\r\n--{tag}\r\nContent-Type: {TYPE}\r\n"
                             f"Content-Range: bytes {a}-{b}/{SIZE}\r\n\r\n").encode())
                body.extend(data[a:b+1])
            body.extend(f"\r\n--{tag}--\r\n".encode())
            yield name, f"multipart/byteranges; boundary={tag}", "", body


@cache
def fixture():
    raw = b"".join(sha256(pack("<Q", n)).digest() for n in range((RAW+31)//32))[:RAW]
    digest = sha256(raw).hexdigest()
    data, frames, p = bytearray(64), [], 0
    for i, size in enumerate(LENGTHS, 1):
        frames.append((len(data), len(data)+size-1))
        data.extend(raw[p:p+size] + pack("<I", i) + bytes(GAP-4))
        p += size
    need(p == RAW and len(data) + 60*58 + 104 == SIZE, "frame extent")
    return digest, data, frames


def provenance(d, serial):
    commit, _, inputs = RUNS[serial]
    inventory = json.dumps(d["inputs"], sort_keys=True, separators=(",", ":")).encode()
    need(len(d["inputs"]) == 13 and sha256(inventory).hexdigest() == inputs, "input hashes")
    need(d["run"] == f"REPO-REMOTE-014/RUN-20270102-{serial}-{commit[:7]}-linux-x64"
         and d["complete"] is True and d["revision"] == commit and d["dirty"] is False
         and d["nginx"] == "3f804ae7dda33a8368993d5d6087bfbc5fbf8c8ed1760af12fc9e8a74966d8a7"
         and (d["delayNs"], d["bodyRate"], d["quantum"]) == (20_000_000, RATE, Q), "source or policy")
    begin, end = [datetime.fromisoformat(d[k]) for k in ("started", "ended")]
    need(begin.strftime("%Y%m%d") == "20270102" and d["issues"] == [13, 148], "run identity")
    need(begin.tzinfo == end.tzinfo == timezone.utc and 0 < (end-begin).total_seconds() <= 100
         and 0 < d["elapsedNs"] <= 100*NS and d["cells"][-1]["end"] <= min(90*NS, d["elapsedNs"]), "budget")
    if serial == "001":
        need("auditedNs" not in d, "unexpected clock")
    else:
        need(type(d.get("auditedNs")) is int and d["elapsedNs"] <= d["auditedNs"] <= 100*NS, "audit clock")
    need(d["engine"] == "net10.0 Release JIT" and "Microsoft.NETCore.App 10.0.16" in d["runtimes"]
         and d["python"] == "3.14.10" and d["sdk"] == "11.0.101" and d["version"] == "nginx version: nginx/1.26.3"
         and d["affinity"] == [3, 4] and d["machine"] == "x86_64" and d["processors"] == "2"
         and d["tiered"] is None and d["cpu"] == "AMD EPYC 9V74 80-Core Processor", "host")
    f = d["fixture"]
    need((f["bytes"], f["gap"], f["lengths"], f["physical"]) == (RAW, GAP, LENGTHS, SIZE), "fixture")
    head = pack("<8sHH4xQ8x", b"CSREF001", 1, 96, 1) + sha256(b"main").digest() + bytes.fromhex(f["head"])
    need(d["metadata"].keys() == META.keys() and
         sha256(head + sha256(head).digest()).hexdigest() == d["metadata"][".head"], "named ref")


def service(c):
    get, q = c["gets"], c["charges"]
    ready = drain = c["start"]
    left = [g["size"] for g in get]
    sent, done = {}, {}
    for j, n, r, s, w, t in q:
        need(all(type(v) is int for v in (j, n, r, s, w, t)) and
             0 <= j < len(get) and 0 < n == min(Q, left[j]), "charge partition")
        need(max(ready, done.get(j, get[j]["headers"])) <= r <= s and drain <= s
             and s + delay(n) <= w <= t <= c["end"], "FIFO or rate")
        left[j] -= n
        ready, drain, sent[j], done[j] = r, t, w, t
    need(not any(left), "unpaid body")
    return sent, done


def timings(rd, pieces, start, releases, envelope):
    timing = ("firstVerifiedTicks", "longestWaitTicks", "restoreTicks")
    need(all(type(rd[k]) is int for k in timing), "integer ticks")
    first, longest, restore = [rd[k]*100 for k in timing]
    # Each worker gets the entire response before verifying any of its keys.
    # Writes give the causal lower bounds. A drain can return after client delivery.
    first_body, final = min(releases), max(releases)
    need(0 < first <= longest <= restore <= envelope and first+99 >= first_body-start
         and restore+99 >= final-start and first+28*longest+99 >= final-start
         and (longest == first or first+longest <= restore), "timing envelope")
    required = sum(delay(x[1]) for x in pieces)
    excess = sum(w-s for _, _, _, s, w, _ in pieces) - required
    draining = sum(t-w for _, _, _, _, w, t in pieces[:-1])
    idle = sum(b[3]-a[5] for a, b in zip(pieces, pieces[1:]))
    setup = pieces[0][3]-start
    need(final-start == setup+required+excess+draining+idle, "relay decomposition")
    return first, longest, restore, final-start, setup, required, excess, draining, idle, restore-(final-start)


def audit(d, serial):
    provenance(d, serial)
    digest, data, frames = fixture()
    names = {key: f"{i}{key}" for i, key in enumerate([*META, ".pack"])}
    tags, links, rows, boundaries = {}, {}, [], iter(range(1, 17))
    log = iter(d["origin"])
    last = charged = chunks = count = 0
    for i, (mode, c) in enumerate(zip(ORDER, d["cells"], strict=True)):
        client, get, q = c["client"], c["gets"], c["charges"]
        peak = 1 if mode == "join" else 2
        need(last <= c["start"] < c["end"] <= c["start"] + 40*NS and
             c["mode"] == client["mode"] == mode and client["PeakConcurrency"] == peak
             and c["files"] == [digest]*2 and len(client["reads"]) == 2, "cell")
        last = c["end"]
        # Here the nginx log and relay arrival order coincide. Other runs can reorder.
        sent, done = service(c)
        chunks += len(q)
        charged += sum(x[1] for x in q)
        arrival, conns = c["start"], {}
        for j, g in enumerate(get):
            o, key, conn = next(log), g["key"], g["connection"]
            need(max(arrival, conns.get(conn, 0)) <= g["arrival"] <= g["forward"]-20_000_000
                 and g["forward"] <= g["headers"] <= sent[j], "relay order")
            conns[conn], arrival = done[j], g["arrival"]
            need(tags.setdefault(key, g["tag"]) == g["tag"], "validator change")
            ident = links.setdefault((i, conn), o["connection"])
            need(o == dict(method="GET", key=names[key], ranges=g["ranges"], code=g["code"], size=g["size"],
                           cache="", content=g["content"].split(";")[0], connection=ident,
                           conditional=bool(g["match"])), "origin correspondence")
            count += 1
        need(len(conns) == 1 + peak, "connection reuse")
        j = 0
        for warm, rd in enumerate(client["reads"]):
            for key in ([".head"]*2 if warm else [*META, ".head"]):
                g = get[j]
                need(g["arrival"] >= max((done[k] for k in range(j)), default=c["start"]), "pin ordering")
                need((g["key"], g["size"], g["body"], g["code"], g["content"], g["match"], g["ranges"], g["span"])
                     == (key, META[key], d["metadata"][key], 200, TYPE, "", "", ""), "pin")
                j += 1
            base = sent[j-1]
            expect = list(bodies(frames, data, mode, boundaries, get[j:]))
            lo, hi = j, j + len(expect)
            batches = get[lo:hi]
            # Cold and warm each create a fresh binding even on the same connection.
            start = get[lo]["arrival"]
            need(done[lo-1] <= start, "metadata barrier")
            total = sum(len(item[-1]) for item in expect)
            fetched = 2326605 if mode == "join" else RAW
            need(total == (2100622 if mode == "multipart" else fetched), "body bytes")
            etag = tags[".pack"]
            for g, (name, mime, span, body) in zip(batches, expect, strict=True):
                need((g["key"], g["code"], g["ranges"], g["content"], g["span"], g["size"], g["body"]) ==
                     (".pack", 206, name, mime, span, len(body), sha256(body).hexdigest()), "representation")
            need([g["match"] for g in batches] == [""]*peak + [etag]*(len(batches)-peak), "If-Match")
            active = high = 0
            for _, delta in sorted((stamp, delta) for k in range(lo, hi) for stamp, delta in
                                   ((get[k]["arrival"], 1), (done[k], -1))):
                active += delta
                high = max(high, active)
            need(high == peak, "GET overlap")
            stats = dict(CacheHits=5*warm, ImmutableDownloads=5*(1-warm), MetadataBytesDownloaded=256 if warm else 6150,
                         requests=hi-lo, received=total, Fetched=fetched, Ranges=1 if mode == "join" else 29,
                         Occurrences=29, OutputBytes=RAW, MultipartAvailable=True if mode == "multipart" else None,
                         digest=digest)
            need(stats.items() <= rd.items(), "client accounting")
            pieces = [x for x in q if lo <= x[0] < hi]
            limit = last if warm else get[hi]["arrival"]
            times = timings(rd, pieces, start, [sent[k] for k in range(lo, hi)], limit-base)
            rows.append((mode, "warm" if warm else "cold", *times))
            j = hi
        need(j == len(get), "unexpected requests")
    need(count == len(d["origin"]) == 190 and len(links) == len(set(links.values())) == 16 and
         len(set(tags.values())) == 7 and (chunks, charged) == (918, 26136260), "totals")
    return rows


def negative(d, serial):
    # Test the semantic checks directly, after identifying the untouched artifact.
    rejected = []

    def reject(label, expected, *changes):
        old = [(obj, key, obj[key]) for obj, key, _ in changes]
        try:
            for obj, key, value in changes:
                obj[key] = value
            audit(d, serial)
        except ValueError as error:
            need(str(error) == expected, f"{label} failed for a different reason")
            rejected.append(label)
        else:
            raise ValueError(f"{label} accepted")
        finally:
            for obj, key, value in old:
                obj[key] = value

    s, j, m = d["cells"][:3]
    read, mime, q = j["client"]["reads"][0], m["gets"][7], s["charges"]
    limit = j["gets"][8]["arrival"] - j["charges"][6][4]
    reject("before complete body", "timing envelope", (read, "firstVerifiedTicks", 500000),
           (read, "longestWaitTicks", 500000))
    reject("includes final ref", "timing envelope", (read, "restoreTicks", limit//100+1))
    reject("UTC", "budget", (d, "ended", "2027-01-03T00:00:00+00:00"))
    reject("collection", "budget", (d, "elapsedNs", 91*NS), (d["cells"][-1], "end", 90*NS+1))
    reject("elapsed", "budget", (d, "elapsedNs", 100*NS+1))
    if serial == "002":
        for bad in (None, d["elapsedNs"]-1, 100*NS+1):
            reject(f"audit={bad}", "audit clock", (d, "auditedNs", bad))
    reject("overcharge", "charge partition", (q[7], 1, Q+1))
    reject("early write", "FIFO or rate", (q[7], 4, q[7][3]+delay(Q)-1))
    reject("overlap", "FIFO or rate", (q[8], 3, q[7][5]-1))
    reject("short delay", "relay order", (mime, "forward", mime["arrival"]+19_999_999))
    reject("boundary", "representation", (mime, "content", mime["content"][:-1]+"9"))
    reject("MIME body", "representation", (mime, "body", "0"*64))
    reject("joined body", "representation", (j["gets"][7], "body", "0"*64))
    reject("ref", "named ref", (d["fixture"], "head", "0"*64))
    reject("condition", "If-Match", (s["gets"][9], "match", ""), (d["origin"][9], "conditional", False))
    reject("connection", "origin correspondence", (d["origin"][0], "connection", 99))
    reject("file", "cell", (j["files"], 1, "b"*64))
    reject("cache", "client accounting", (read, "ImmutableDownloads", 6))
    reject("source", "input hashes", (d["inputs"], next(iter(d["inputs"])), "0"*64))
    audit(d, serial)
    print(f"{serial} - {len(rejected)} rejected, restored input accepted.", ", ".join(rejected))


def replay(path, mutate):
    raw = path.read_bytes()
    digest = sha256(raw).hexdigest()
    serial = next((s for s, pins in RUNS.items() if pins[1] == digest), None)
    need(serial, "unrecognized capture SHA-256")
    record = json.loads(raw)
    rows = audit(record, serial)
    if mutate:
        return negative(record, serial)
    print(record["run"])
    print("190 GETs, 918 charges, 26136260 body B, 12 files. Durations in ms.")
    print("mode phase first longest restore relay setup minimum excess drains idle outside")
    for mode, phase, *durations in rows:
        print(mode, phase, *(f"{t/1e6:.3f}" for t in durations))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("files", nargs="+", type=Path)
    cli.add_argument("--mutate", action="store_true", help="run in-memory rejection checks instead of the table")
    args = cli.parse_args()
    for path in args.files:
        replay(path, args.mutate)
