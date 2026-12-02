"""Independent actual-image audit of the matched live-set experiment."""
import hashlib
import io
import json
from pathlib import Path
import struct
import sys
from audit_a1b import parse_image, require

PHASE = "A1D_MATCHED_LIVE_SET_SYNTHETIC_ONLY"
SCHEDULES = {"all": list(range(16)), "clustered-half": list(range(8)),
             "alternating-half": list(range(0, 16, 2)), "sparse-quarter": [0, 4, 8, 12]}
CHUNK = 131072


def sha(body):
    return hashlib.sha256(body).hexdigest()


def fixture(i):
    if i < 8:
        return bytes([i + 1]) * CHUNK
    return b"".join(hashlib.sha256(struct.pack("<ii", i, j)).digest() for j in range(CHUNK // 32))


def inspect(path, suite, lane):
    out = io.BytesIO()
    metrics, locations = parse_image(path, suite, out, lane)
    image = path.read_bytes()
    gs = struct.unpack_from("<q", image, 40)[0]
    gcount, ncount = struct.unpack_from("<ii", image, 16)
    cs = gs + gcount * 32
    hs = cs + ncount * 32
    keys = [None] * ncount
    for i in range(ncount):
        key, ordinal = struct.unpack_from("<32si", image, hs + 36 * i)
        keys[ordinal] = key.hex()
    groups = []
    for g in range(gcount):
        off, stored, raw, first, count, encoding, crc = struct.unpack_from("<q5iI", image, gs + 32 * g)
        members = []
        for i in range(first, first + count):
            gi, start, size, _ = struct.unpack_from("<3i20s", image, cs + 32 * i)
            require(gi == g, "group member")
            members.append((keys[i], start, size))
        groups.append(dict(encoded=image[off:off+stored], raw=raw, first=first,
                           encoding=encoding, crc=crc, members=members))
    decoded = out.getvalue()
    chunks = {key: decoded[offset:offset+length] for key, (offset, length) in locations.items()}
    return metrics, groups, keys, chunks


def audit_row(row, source, dest, fixture_bytes):
    sm, sg, sk, sc = source
    dm, dg, dk, dc = dest
    schedule, policy = row["Schedule"], row["Policy"]
    indices = SCHEDULES[schedule]
    live_keys = [sk[i] for i in indices]
    live = set(live_keys)
    expected = b"".join(fixture_bytes[i] for i in indices)
    geometry, desired, copied, rewritten = [], [], [], []
    expected_group_members = []
    for i, g in enumerate(sg):
        members = [m[0] for m in g["members"]]
        selected = [k for k in members if k in live]
        geometry.append(dict(Ordinal=i, Live=len(selected), Count=len(members),
                             Stored=len(g["encoded"]), Raw=g["raw"]))
        if not selected:
            continue
        if policy == "K" or (policy == "H" and selected == members):
            desired.extend(members)
            copied.append(i)
            expected_group_members.append(members)
        else:
            desired.extend(selected)
            rewritten.append(i)
            expected_group_members.append(selected)
    require(dk == desired and len(set(dk)) == len(dk), "destination inventory/order")
    require(all(dc[k] == sc[k] for k in dk) and b"".join(dc[k] for k in live_keys) == expected,
            "destination bytes or live restore")
    temporary = 0
    if policy in ("H", "K"):
        require([[m[0] for m in g["members"]] for g in dg] == expected_group_members, "hybrid group geometry")
        touched = [i for i, g in enumerate(geometry) if g["Live"]]
        for output_group, i in zip(dg, touched):
            if i in copied:
                require(all(output_group[k] == sg[i][k] for k in ("encoded", "raw", "encoding", "crc", "members")),
                        "copy-through changed encoded group")
            else:
                temporary += 168 + 32 + 68 * len(output_group["members"]) + len(output_group["encoded"])
    actual = dict(
        ImageSha256=dm["Sha256"], LiveSha256=sha(expected), LiveChunks=len(live), RetainedChunks=len(dk),
        LiveBytes=len(expected), RetainedRawBytes=dm["RawPayload"], DeadRawBytes=dm["RawPayload"]-len(expected),
        PhysicalBytes=dm["Physical"], PayloadBytes=dm["Payload"], MetadataBytes=dm["Metadata"], Groups=dm["Groups"],
        SourceFullGroups=sum(g["Live"] == g["Count"] for g in geometry),
        SourcePartialGroups=sum(0 < g["Live"] < g["Count"] for g in geometry),
        SourceDeadGroups=sum(g["Live"] == 0 for g in geometry),
        OriginalCopiedGroups=len(copied), OriginalCopiedBytes=sum(len(sg[i]["encoded"]) for i in copied),
        RewriteGroups=len(rewritten), RewriteSourceFetched=sum(len(sg[i]["encoded"]) for i in rewritten),
        RewriteSourceDecoded=sum(sg[i]["raw"] for i in rewritten),
        RewriteInputBytes=sum(len(sc[k]) for i in rewritten for k, _, _ in sg[i]["members"] if k in live),
        TemporaryPhysicalBytes=temporary, SourceGroups=geometry)
    require(all(row[k] == v for k, v in actual.items()), "independent metric ledger")
    require(policy == "K" or actual["DeadRawBytes"] == 0, "dead bytes retained by exact policy")
    return actual


def main():
    root = Path(sys.argv[1])
    doc = json.loads((root / "result.json").read_text(encoding="utf-8"))
    require(doc["phase"] == PHASE, "phase")
    expected = {(s,l,t,p) for s in ("sha256","blake3") for l in ("C1","C2","C3")
                for t in SCHEDULES for p in ("R","H","K")}
    require(len(doc["rows"]) == len(expected) == 72 and
            {(r["Suite"],r["Lane"],r["Schedule"],r["Policy"]) for r in doc["rows"]} == expected,
            "row matrix")
    fixture_bytes = [fixture(i) for i in range(16)]
    reports = []
    names = set()
    for suite in ("sha256","blake3"):
        for lane in ("C1","C2","C3"):
            tag = suite + "-" + lane
            name = tag + "-source.cslab2"
            names.add(name)
            source = inspect(root / name, suite, lane)
            require([source[3][k] for k in source[2]] == fixture_bytes, "independent source fixture")
            for row in doc["rows"]:
                if (row["Suite"],row["Lane"]) != (suite,lane):
                    continue
                file = tag + "-" + row["Schedule"] + "-" + row["Policy"] + ".cslab2"
                require(row["File"] == file and file not in names, "image name")
                names.add(file)
                actual = audit_row(row, source, inspect(root / file,suite,lane), fixture_bytes)
                reports.append(dict(suite=suite,lane=lane,schedule=row["Schedule"],policy=row["Policy"],**actual))
    require({p.name for p in root.glob("*.cslab2")} == names and len(names) == 78, "image inventory")
    (root / "audit.json").write_text(json.dumps(dict(phase=PHASE,rows=reports,images=78),indent=2),encoding="utf-8")
    print("72/72 matched live-set policies and 78 actual images independently verified")


if __name__ == "__main__":
    main()
