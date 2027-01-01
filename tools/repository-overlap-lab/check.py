"""Verify captured REPO-INGEST-006 files independently, or check a compact evidence matrix."""

import argparse
from collections import Counter
import gzip
from hashlib import sha256
import io
import json
from pathlib import Path
import struct
import time

from capture import EXPERIMENT, REPO, digest, require, sample
from v1_pack_verifier import export
from v1_repository_process import _inspect_rows


def payload(key):
    number = struct.pack("<I", key)
    if key % 2:
        return b"".join(sha256(number + struct.pack("<I", j)).digest() for j in range(4))
    return number * 32


def inputs(overlap, writer):
    common = 516 if overlap == 50 else 1032
    suffix = [common + (1032 - common) * writer + j for j in range(1032 - common)]
    return list(range(7)) + list(range(8, common)) + suffix + [7, 0]


def totals(snapshot):
    counts = Counter()
    for path, size in snapshot["files"].items():
        p = Path(path)
        if p.suffix == ".pack":
            kind = "private" if len(p.parts) > 1 else "installed"
        elif path.startswith("ingest-"):
            kind = "receipts" if p.suffix in (".ack", ".spent") else "journal"
        elif path == "ingest.domain":
            kind = "domain"
        elif p.suffix in (".gen", ".root", ".gic", ".gix", ".csm"):
            kind = "immutable"
        else:
            kind = "other"
        counts[kind] += size
    return counts


def installed(snapshot):
    return {path[:-5]: size for path, size in snapshot["files"].items()
            if "/" not in path and path.endswith(".pack")}


def audit(data):
    n, overlap = data["writers"], data["overlap"]
    require(data["capture"] == "COMPLETE" and not data["dirty"], "Incomplete or dirty capture")
    require(data["experiment"] == EXPERIMENT and data["commit"][:7] in data["runId"], "Run identity")
    require(sha256(json.dumps(data["sources"], sort_keys=True).encode()).hexdigest() == data["definitionSha256"],
            "Definition fingerprint")
    require((n, overlap) in ((2, 50), (2, 100), (4, 50), (4, 100)), "Unknown cell")
    require(data["suite"] == ("sha" if (n, overlap) in ((2, 50), (4, 100)) else "blake"), "Suite")
    m = n - 1 if overlap == 50 else 0
    s = data["snapshots"]
    seed, before, recover = (data[key]["outcome"] for key in ("seed", "cut", "recover"))
    base = installed(s["seed"])
    active = installed(s["clean"])
    previous = installed(s["before"])
    require(len(base) == 1 and len(active) == 2 + m and len(previous) == 1 + 2*n + m, "Physical geometry")
    require(active.items() <= previous.items() and base.items() <= active.items(), "Physical owner changed")
    require(installed(s["rebuilt"]) == active, "Rebuild altered packs")
    require(seed["Sequence"] == 1 and seed["Locations"] == 8 and seed["scratch"] == 0, "Seed geometry")
    require(seed["head"] == s["seed"]["head"] and seed["packs"] == list(base), "Seed pin")
    require(before["Locations"] == 1032 + 516*m and before["Sequence"] == 2 + m, "Live geometry")
    require(before["scratch"] == 92 * before["Locations"], "512-row physical sort did not spill as expected")
    require(before["packs"] == sorted(active) and before["manifest"] == seed["manifest"] and
            before["csmSha256"] == seed["csmSha256"], "Active membership or CSM")
    require(all(s[t]["head"] == before["head"] for t in ("before", "interrupted", "clean")), "Head changed")
    require(recover["interrupted"] == recover["clean"] == before, "Recovery altered live projection")
    require(recover["rebuilt"] == dict(before, Sequence=3 + m, head=s["rebuilt"]["head"]), "Rebuild drift")

    require(len(s["intent1"]["journals"]) == n and len(s["intent2"]["journals"]) == 2*n, "Gated attempts")
    require(len(s["before"]["journals"]) == 2*n + m, "Missing attempts")
    for t in ("seed", "clean", "rebuilt"):
        require(not s[t]["journals"], "Residual workspace")
    require(totals(s["before"])["receipts"] == 32 * (2*n + m) and
            totals(s["before"])["journal"] == 272 * (2*n + m), "Journal geometry")
    middle = installed(s["interrupted"])
    moved = previous.keys() - middle.keys()
    require(active.items() <= middle.items() <= previous.items() and len(moved) == 1, "Interrupted return")
    orphan = next(iter(moved))
    files = s["interrupted"]["files"]
    require(any(k.endswith(f"/stage/{orphan}.pack") and files[k] == previous[orphan] for k in files)
            and any(k.endswith(f"/{orphan}.spent") and files[k] == 32 for k in files), "Spent proof")
    require(recover["ReturnedPacks"] == 2*n-2 and recover["Workspaces"] == len(s["interrupted"]["journals"])
            and recover["Unrecognized"] == recover["Unproven"] == 0, "Resume or uncertainty")

    order = list(reversed(range(n))) if data["reverse"] else list(range(n))
    require([w["writer"] for w in data["workers"]] == order, "Wrong release order")
    for rank, worker in enumerate(data["workers"]):
        w = worker["outcome"]
        retry = int(rank > 0 and overlap == 50)
        changed = rank == 0 or bool(retry)
        require(w["basis"] == seed["head"] and w["head"] == s[f"done{worker['writer']}"]["head"] and
                w["Sequence"] == 2 + min(rank, m), "Unexpected writer head")
        require(w["Rebases"] == int(rank > 0) and w["Changed"] is changed and w["swapped"] == int(changed)
                and w["staged"] == 1 + retry, "CAS outcome")
        require(w["intents"] == w["installs"] == 2 + retry and w["copied"] == 1024 + 516*retry
                and w["encodes"] == 1032, "Unexpected filter, install or re-encode")
    for row in [*data["workers"], data["seed"], data["cut"], data["recover"]]:
        require(row["peakRss"] > 0 and row["runtime"] == data["seed"]["runtime"], "Worker environment")
        require(all(type(p[k]) is int and p[k] >= 0 for p in row["phases"] for k in ("wallUs", "cpuUs", "allocated")),
                "Invalid phase measurement")


def replay(out, data):
    root, archive = out / "store", out / "installed"
    n, overlap = data["writers"], data["overlap"]
    suite = 2 if data["suite"] == "sha" else 1
    s, old, current = data["snapshots"], data["seed"]["outcome"], data["cut"]["outcome"]
    require(sample(root, current["Sequence"] + 1) == s["rebuilt"], "Store changed since capture")
    require(all(digest(REPO / k) == v for k, v in data["sources"].items()), "Use matching lab and oracle sources")
    require({p.stem: p.stat().st_size for p in archive.glob("*.pack")} == installed(s["before"]), "Archive mismatch")
    original = out / "store.csm"
    require(digest(original) == old["csmSha256"] and
            original.read_bytes() == (root / f"{old['csmSha256']}.csm").read_bytes(), "Seed CSM bytes")
    manifests = [(suite, 0, bytes.fromhex(old["manifest"]), bytes.fromhex(old["csmSha256"]), original.stat().st_size)]
    writers = [inputs(overlap, w) for w in range(n)]
    expected = sorted(set().union(*writers))
    ids = {payload(i): i for i in expected}
    require(len(ids) == current["Locations"] and len(set.intersection(*map(set, writers))) == 1032*overlap//100,
            "Corpus geometry")
    group = {Path(p).stem: p.split("/")[0] for p in s["before"]["files"] if p.endswith(".ack")}
    require(len(group) == len(set(group.values())) == len(s["before"]["journals"]), "One receipt per attempt")
    rows, lines, members, role, verified = {}, {}, {}, {}, {}
    for path in sorted(archive.glob("*.pack")):
        name = path.stem
        kind = "seed" if name in old["packs"] else {"00": "original", "01": "filtered", "02": "retry"}[group[name][-2:]]
        output = io.BytesIO()
        with path.open("rb") as stream:
            pack = export(stream, output)
        d = pack.descriptor
        require(d.suite == suite and d.pack_id.hex() == name, "Suite or PackId")
        require(d.physical == 168 + 60*d.count + sum(f.stored for f in pack.frames), "Fixed24 ledger")
        raw = output.getvalue()
        keys = [ids[raw[i:i+128]] for i in range(0, len(raw), 128)]
        require(len(keys) == len(set(keys)) == d.count, "Duplicate or missing bytes in one pack")
        require(all(f.raw == 128 and f.encoding == 1 - k % 2 for f, k in zip(pack.frames, keys, strict=True)),
                "Raw/Zstd assignment")
        rows[name] = (suite, 0, d.pack_id, d.digest, d.physical, d.count)
        lines[name] = [f"{f.chunk_id.hex()} {name} {d.digest.hex()} {f.ordinal} {f.offset} {f.raw} "
                       f"{f.stored} {f.crc} {f.encoding}\n" for f in pack.frames]
        members[name], role[name] = keys, kind
        verified[name] = dict(role=kind, count=d.count, zstd=sum(f.encoding for f in pack.frames),
                              physical=d.physical, sha256=d.digest.hex(), rawSha256=sha256(raw).hexdigest())
        if kind != "seed":
            staged = group[name] + "/stage/" + name + ".pack"
            require(any(snap["files"].get(staged) == d.physical for snap in s.values()), "Missing staged sample")
            require(s["before"]["files"].get(group[name] + "/" + name + ".ack") == 32, "Missing receipt")
    order = [w["writer"] for w in data["workers"]]
    require(sorted(members[p] for p in group if role[p] == "original") == sorted(x[:-1] for x in writers),
            "Original inputs")
    require(sorted(members[p] for p in group if role[p] == "filtered") == sorted(x[7:-2] for x in writers),
            "Initial filtered inputs")
    require(sorted(members[p] for p in group if role[p] == "retry") ==
            sorted(writers[i][515:-2] for i in order[1:] if overlap == 50), "Retry inputs")
    require(members[old["packs"][0]] == list(range(8)), "Old pack")
    require(sorted(k for p in current["packs"] for k in members[p]) == expected, "Logical owner multiplicity")
    for view in (old, current):
        text = "".join(sorted(line for name in view["packs"] for line in lines[name]))
        require(sha256(text.encode("ascii")).hexdigest() == view["projection"], "Full physical projection")

    # The independent oracle follows each published pin, reads exact root descriptors,
    # decodes retained frames and checks both directions of the GlobalIndex projection.
    live = old["packs"].copy()
    parent = None
    catalogs = []

    def inspect(head):
        nonlocal parent
        state, _, _ = _inspect_rows(root, [rows[p] for p in live], len(catalogs) + 1, parent, head, manifests)
        catalogs.append(state)
        parent = head

    inspect(old["head"])
    for rank, i in enumerate(order):
        if rank == 0 or overlap == 50:
            keys = writers[i][515 if rank else 7:-2]
            winner, = [p for p in current["packs"] if members[p] == keys]
            live.append(winner)
            inspect(s[f"done{i}"]["head"])
    inspect(s["rebuilt"]["head"])
    require(catalogs[-1]["root"] == catalogs[-2]["root"] == current["root"], "Rebuild changed the root")
    corpus = sha256(b"".join(payload(i) for batch in [range(8), *writers] for i in batch)).hexdigest()
    return dict(packs=verified, catalogs=catalogs, corpusSha256=corpus, exact="PASS")


def check(out):
    data = json.loads((out / "capture.json").read_text())
    start = time.monotonic()
    audit(data)
    data["oracle"] = replay(out, data)
    data["checkUs"] = round((time.monotonic() - start) * 1_000_000)
    with (out / "record.json.gz").open("xb") as target:
        target.write(gzip.compress((json.dumps(data, sort_keys=True) + "\n").encode(), mtime=0))
    print(data["runId"], "PASS", data["checkUs"], "us")


def matrix(directory):
    seen = set()
    for path in sorted(directory.glob("*.json.gz")):
        row = json.loads(gzip.decompress(path.read_bytes()))
        audit(row)
        require(row["oracle"]["exact"] == "PASS", "Missing independent validation")
        cell = row["writers"], row["overlap"], row["reverse"]
        require(cell not in seen, "Duplicate cell")
        seen.add(cell)
        before, clean = (totals(row["snapshots"][k]) for k in ("before", "clean"))
        print(row["runId"], *cell, "installed", before["installed"], "retained", clean["installed"])
    require(len(seen) == 8, "Missing cell")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("check", "matrix"))
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    (check if args.mode == "check" else matrix)(args.path.resolve())
