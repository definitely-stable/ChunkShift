"""REPO-REMOTE-010. Independent checks for this fixed two-pack fixture."""
import argparse
import base64
import copy
from functools import lru_cache
from hashlib import sha256, shake_256
import json
from pathlib import Path
from struct import pack, unpack_from
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tools" / name) for name in ("reference", "csm-fixtures")]
import fastcdc_reference as cdc
import decode as csm

MIB = 1 << 20


def require(test, reason):
    if not test:
        raise ValueError(reason)


@lru_cache(maxsize=2)
def source(indexed):
    data = shake_256(b"indexed").digest(4*MIB)*3 if indexed else shake_256(b"forward").digest(3*MIB)
    cuts = cdc.chunk(data, *cdc.PRESETS[0], cdc.load_gear(ROOT))
    parts = [(sha256(data[p:p+n]).digest(), n) for p, n in cuts]
    unique = {key: data[p:p+n] for (key, n), (p, _) in zip(parts, cuts, strict=True)}
    return data, parts, unique


@lru_cache(maxsize=2)
def frames(indexed):
    # Derive raw frame fields, geometry and CRCs directly from logical data.
    previous = 64
    rows = {}
    for number, (key, data) in enumerate(source(indexed)[2].items()):
        rows[key] = (number, previous, len(data), len(data), csm.crc32c(data), 0)
        previous += len(data)
    return rows, previous-64


def projection(objects):
    names = [entry["Name"] for entry in objects]
    require(names == sorted(set(names)), "unique ordered names")
    sizes = [item["Bytes"] for item in objects]
    images = {}
    for i, item in enumerate(objects):
        if names[i].endswith(".pack"):
            require(item["Image"] is None, "pack body in evidence")
            continue
        data = images[i] = base64.b64decode(item["Image"], validate=True)
        require(len(data) == sizes[i], "extent")
        is_csm = names[i].endswith(".csm")
        digest = sha256(data if is_csm else data[:-32]).digest()
        require(is_csm or data[-32:] == digest, "metadata checksum")
        require(names[i] == "ref-main.head" or Path(names[i]).stem == digest.hex(), "object binding")

    ref = names.index("ref-main.head")
    head = images[ref]
    gen = names.index(head[64:96].hex()+".gen")
    generation = images[gen]
    require(head[:8] == b"CSREF001" and len(head) == 128 and head[32:64] == sha256(b"main").digest()
            and generation[:8] == b"CSREPG01" and len(generation) == 192
            and generation[16:24] == head[16:24] == pack("<Q", 1), "generation")
    rid = names.index(generation[64:96].hex()+".root")
    space = "idx-"+generation[128:160].hex()+"/"
    cid = names.index(space+generation[96:128].hex()+".gic")
    root, catalog = images[rid], images[cid]
    require(root[:8] == b"CSROOT01" and len(root) == 408 and unpack_from("<II", root, 16) == (2, 2), "root")
    packs = {}
    for p in (64, 144):
        require(root[p:p+4] == pack("<I", 2), "pack suite")
        row = root[p+4:p+80]
        pid = names.index(row[:32].hex()+".pack")
        require(unpack_from("<Q", row, 64)[0] == sizes[pid], "pack extent")
        packs[row] = pid
    manifests = {}
    for ordinal in range(2):
        p = 224+76*ordinal
        mid = names.index(root[p+36:p+68].hex()+".csm")
        records = []
        verdict = csm.decode(images[mid], records)
        require(verdict["outcome"] == "valid" and verdict["hashSuite"] == csm.SHA256_SUITE
                and verdict["manifestId"] == root[p+4:p+36].hex()
                and root[p:p+4] == pack("<I", 2) and sizes[mid] == unpack_from("<Q", root, p+68)[0], "CSM")
        indexed = verdict["hasBidx"]
        require(records == source(indexed)[1], "source cuts")
        manifests[indexed] = (ordinal, mid)
    require(set(manifests) == {False, True}, "manifest pair")

    # GIC inclusive intervals and each real direct-A image. No copies in this corpus.
    count = unpack_from("<I", catalog, 16)[0]
    require(count >= 32 and catalog[:8] == b"CSIGEN01" and len(catalog) == 96+112*count, "catalog")
    hits = {}
    slots = set()
    for i in range(count):
        level, suite, n, extras, m, low, high, segment = unpack_from("<HHIII32s32s32s", catalog, 64+112*i)
        sid = names.index(space+segment.hex()+".gix")
        slots.add(sid)
        image = images[sid]
        require(level >= 1 and suite == 2 and 1 <= n <= 2 and extras == 0 and 1 <= m <= n
                and len(image) == 96+62*n+76*m and image[:8] == b"CSGIDX01"
                and unpack_from("<IIII", image, 12) == (suite, n, extras, m), "slot")
        keys = [image[k:k+32] for k in range(64, 64+32*n, 32)]
        require((low, high) == (keys[0], keys[-1]) and keys == sorted(set(keys)), "inclusive range")
        table = 64+62*n
        for j, key in enumerate(keys):
            p = 64+32*n
            values = []
            for code, width in zip("IIQIIIH", [4, 4, 8, 4, 4, 4, 2], strict=True):
                values.append(unpack_from("<"+code, image, p+j*width)[0])
                p += n*width
            pack_no = values.pop(0)
            start = table+76*pack_no
            require(key not in hits and pack_no < m, "key or pack reference")
            hits[key] = (sid, packs[image[start:start+76]], tuple(values))

    raw = []
    used = set()
    for indexed in (False, True):
        rows, total = frames(indexed)
        ids = {hits[key][1] for key in rows}
        require(len(ids) == 1 and all(hits[key][2] == row for key, row in rows.items()), "raw frame truth")
        pid = ids.pop()
        require(pid not in used and sizes[pid] == 168+total+60*len(rows), "Fixed24 extent")
        require(next(unpack_from("<I", row, 72)[0] for row in packs if packs[row] == pid) == len(rows), "count")
        used.add(pid)
        raw.append(total)
    require(set(hits) == set(frames(True)[0]) | set(frames(False)[0]) and len(slots) == count, "coverage")
    base = {gen, rid, cid}
    all_meta = base | slots | {item[1] for item in manifests.values()}
    require(all_meta | used | {ref} == set(range(len(names))), "unreferenced object")
    budget = dict(Bytes=sum(sizes)-sum(sizes[p] for p in used), Files=len(all_meta),
                  View=max(sizes[i] for i in slots), Decoded=sum(raw), Pack=max(raw))
    return ref, sizes, budget, base, all_meta, manifests, hits


def expected(case, base, manifests, hits):
    indexed = case != "cut"
    data, parts, _ = source(indexed)
    ordinal, mid = manifests[indexed]
    start, size = {"byte": (17, 1), "cut": (parts[0][1]-25, 61), "repeat": (37, len(data)-110)}[case]
    selected = base | {mid}
    position, occurrences = 0, 0
    windows = []
    for key, n in parts:
        take = min(position+n, start+size)-max(start, position)
        position += n
        if take <= 0:
            continue
        occurrences += 1
        selected.add(hits[key][0])
        # Each entire source pack is below the decode ceiling and the
        # whole CSM below the slice count ceiling. Only output can split.
        if not windows or windows[-1][0]+take > 8*MIB:
            windows.append([0, set()])
        windows[-1][0] += take
        windows[-1][1].add(key)
    require(occurrences <= 256 and frames(indexed)[1] < 8*MIB, "window assumption")
    extents = []
    for _, keys in windows:
        combined = []
        for _, pid, (_, offset, length, *_) in sorted((hits[k] for k in keys), key=lambda h: h[2][1]):
            if combined and combined[-1][1]+combined[-1][2] == offset:
                combined[-1][2] += length
            else:
                combined.append([pid, offset, length])
        extents.extend(combined)
    ranges = [[pid, offset+i, min(4*MIB, length-i)] for pid, offset, length in extents
              for i in range(0, length, 4*MIB)]
    result = dict(OutputBytes=size, Windows=len(windows), Occurrences=occurrences,
                  WindowKeys=sum(len(keys) for _, keys in windows), InputHits=0, Packs=len(windows),
                  Ranges=len(extents), Fetched=sum(n for _, _, n in ranges), Authenticated=0, Rejections=0,
                  MaximumWindowBytes=max(n for n, _ in windows))
    if case == "repeat":
        require(len(windows) >= 2 and occurrences > result["WindowKeys"] > len(selected)-4, "cross-window repeats")
    return selected, dict(Case=case, Ordinal=ordinal, Offset=start, Length=size, Result=result,
                          Ranges=ranges, ReceivedBytes=result["Fetched"], Retries=0,
                          Digest=sha256(data[start:start+size]).hexdigest())


def audit(records):
    rows = iter(records)
    inventory = next(rows)
    require(inventory["Kind"] == "inventory", "inventory")
    objects = inventory["Objects"]
    ref, sizes, full, base, all_meta, manifests, hits = projection(objects)
    require(inventory["Verified"] == len(objects)-1 and inventory["VerifiedBytes"] == sum(sizes)-128,
            "verified publication")
    cases = {case: expected(case, base, manifests, hits) for case in ("byte", "cut", "repeat")}
    tiny = cases["byte"][0]
    tight = dict(full, Files=len(tiny), Bytes=128+sum(sizes[i] for i in tiny))
    view = tiny - base - {manifests[True][1]}
    require(len(view) == 1 and len(tiny) == 5, "single GIX")
    report = []
    failures = []

    def observation(cache, budget):
        row = next(rows)
        require(row["Cache"] == cache and row["Budget"] == budget, "cache identity or policy")
        disk = row["Disk"]
        require(disk == sorted(set(disk)) and set(disk) <= all_meta and len(disk) <= budget["Files"]
                and 128+sum(sizes[i] for i in disk) <= budget["Bytes"], "disk quota")
        return row

    def restore(case, scoped, phase, cache, budget):
        row = observation(cache, budget)
        need, target = cases[case]
        disk = need if scoped else all_meta
        gets = row["Gets"]
        warm = phase == "warm"
        require(row["Kind"] == "restore" and row["Scoped"] is scoped and row["Phase"] == phase,
                "admission mode")
        require(all(row[k] == v for k, v in target.items()), "verified output or physical plan")
        require(set(row["Disk"]) == disk and row["PinAllocated"] > 0, "held objects or allocation")
        require(gets[0] == ref == gets[-1] and sorted(gets[1:-1]) == ([] if warm else sorted(disk)),
                "wrong selected objects, duplicate GET or ref")
        require(row["CacheHits"] == (len(disk) if warm else 0) and row["ImmutableDownloads"] == len(gets)-2
                and row["MetadataBytesDownloaded"] == sum(sizes[i] for i in gets), "metadata accounting")
        report.append((case, "range" if scoped else "full", phase, len(gets), row["MetadataBytesDownloaded"],
                       len(disk), sum(sizes[i] for i in disk), len(row["Ranges"]), row["ReceivedBytes"],
                       row["Result"]["Windows"], row["Result"]["WindowKeys"], row["PinAllocated"]))

    def deny(test, cache, budget, error="IndexLimitException"):
        row = observation(cache, budget)
        require(row["Kind"] == "denied" and row["Test"] == test and row["Error"] == error, "failure contract")
        gets, disk = row["Gets"], set(row["Disk"])
        if test in ("scope", "decoded", "pack", "receipt"):
            require(gets == [] and disk == (tiny if test == "scope" else set()), "preflight I/O")
        else:
            require(gets[0] == ref and set(gets[1:]) <= all_meta and len(set(gets)) == len(gets),
                    "failure admission request")
            if test in ("bytes", "files", "selected"):
                require(disk == tiny-view and set(gets[1:]) == tiny, "uncommitted segment")
            elif test == "warm-full":
                require(gets == [ref] and disk == tiny, "pinned object eviction")
            elif test == "omitted-full":
                other = manifests[False][1]
                require(other in gets and other not in disk and not set(gets).intersection(tiny), "omitted CSM")
            elif test == "view":
                require(not disk.intersection(view), "oversize image")
            else:
                require(disk < base and set(gets[1:]) == base, "oversize catalog")
        failures.append((test, error, len(gets), len(disk)))

    cache = 0
    for case in cases:
        for scoped in (False, True):
            cache += 1
            for phase in ("cold", "warm"):
                restore(case, scoped, phase, cache, full)
    # The two nested failures are emitted during the active tight restore.
    deny("cold-full", 7, tight)
    deny("warm-full", 7, tight)
    deny("scope", 7, tight, "InvalidOperationException")
    restore("byte", True, "tight", 7, tight)
    for cache, key in enumerate(("Bytes", "Files", "View", "Decoded", "Pack"), 8):
        limit = (tight if cache <= 9 else full).copy()
        limit[key] -= 1
        deny(key.lower(), cache, limit)
    deny("receipt", 13, full, "ArgumentException")
    deny("selected", 14, full, "InvalidDataException")
    restore("byte", True, "omitted", 15, full)
    deny("omitted-full", 15, full, "InvalidDataException")
    end = next(rows)
    require(end["Kind"] == "end" and end["Runtime"].startswith("10.") and end["PeakWorkingSet64"] > 0
            and next(rows, None) is None, "completion")
    return report, failures, full, tight, end


def controls(records):
    tests = {
        "inventory": lambda r: r[0]["Objects"][0].update(Bytes=1),
        "missing-row": lambda r: r.pop(2),
        "missing-ref": lambda r: r[1]["Gets"].pop(),
        "extra-get": lambda r: r[2]["Gets"].insert(1, r[1]["Gets"][1]),
        "other-slot": lambda r: r[3]["Gets"].__setitem__(-2, r[3]["Gets"][1]),
        "same-size-wrong-byte": lambda r: r[3].update(Offset=18),
        "data": lambda r: r[7].update(Digest="0"*64),
        "range": lambda r: r[10]["Ranges"][0].__setitem__(1, 0),
        "windows": lambda r: r[12]["Result"].update(Windows=1),
        "quota": lambda r: r[13]["Budget"].update(Files=4),
        "failure": lambda r: r[-2].update(Error="IndexLimitException"),
        "warm-hit": lambda r: r[4].update(CacheHits=0),
        "bytes": lambda r: r[1].update(MetadataBytesDownloaded=128),
        "cold-disk": lambda r: r[3]["Disk"].pop(),
        "trailing": lambda r: r.append({}),
    }
    for name, change in tests.items():
        bad = copy.deepcopy(records)
        change(bad)
        try:
            audit(bad)
        except (ValueError, StopIteration):
            continue
        raise ValueError(f"mutation accepted: {name}")
    print("mutations rejected", len(tests), *tests)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path)
    parser.add_argument("--mutate", action="store_true")
    args = parser.parse_args()
    records = [json.loads(line) for line in args.trace.read_text(encoding="utf-8").splitlines()]
    report, failures, full, tight, end = audit(records)
    print("full", full, "tight", tight, "runtime", end)
    print("case mode phase metadata_GETs body_B disk_count disk_B range_GETs data_B windows keys pin_allocated_B")
    for item in report:
        print(*item)
    print("control error metadata_GETs disk_count")
    for item in failures:
        print(*item)
    if args.mutate:
        controls(records)
