"""Independent #11 generation oracle and local process publication cuts."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from hashlib import sha256
import json
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile

from test_v1_segment_oracle import catalog, seal, segment
from v1_pack_verifier import verify
from v1_scale import DLL, PROFILES, REPO, require
from v1_segment_oracle import compare, read_catalog
from v1_vectors import encode


NAME = "main"
ROW = struct.Struct("<HH32s32sQI")
CSM = struct.Struct("<HH32s32sQ")
CUTS = ("packs-ready", "gix-staged", "gix-installed", "gic-installed", "index-ready", "root-installed",
        "generation-installed", "ref-staged", "candidate-opened", "index-admitted",
        "dependencies-checked", "ref-swapped", "ref-synced")
COMPACT_CUTS = ("gix-staged", "gix-installed", "ref-swapped")


def fixtures():
    return [encode("raw", 2, b"B" * 32, [(b"", None), (b"abc", None)]),
            encode("compressed", 2, b"A" * 32, [(b"abc", bytes.fromhex("28b52ffd2003190000616263")),
                                                (b"", bytes.fromhex("28b52ffd2000010000"))]),
            encode("other-suite", 1, b"C" * 32, [(b"abc", None)])]


def _pack_path(directory, pack):
    return directory / (pack["packId"] + ".pack")


def _pack_bytes(pack):
    return bytes.fromhex(pack["packHex"])


def _row(pack):
    data = _pack_bytes(pack)
    return (pack["suiteCode"], 0, bytes.fromhex(pack["packId"]), sha256(data).digest(),
            len(data), len(pack["frames"]))


def _exact(path, size):
    with path.open("rb") as stream:
        data = stream.read(size + 1)
    require(len(data) == size, f"Unexpected length for {path.name}")
    return data


def _object(path, magic, size, flags=0, tail=0, pin=None):
    data = _exact(path, size + tail + 32)
    require(struct.unpack_from("<8sHHHH", data) == (magic, 1, size, flags, 0), f"{magic} header")
    require(sha256(data[:-32]).digest() == data[-32:], f"{magic} footer")
    require(pin is None or pin == data[-32:].hex(), f"{magic} pin")
    return data[:-32]


def _read_ref(directory, sequence):
    ref = _object(directory / f"ref-{NAME}.head", b"CSREF001", 96)
    require(struct.unpack_from("<QQ", ref, 16) == (sequence, 0), "Ref sequence")
    require(ref[32:64] == sha256(NAME.encode("ascii")).digest(), "Ref name")
    return ref[64:96].hex()


def inspect(directory, packs, sequence, parent=None, generation=None):
    return _inspect_rows(directory, [_row(p) for p in packs], sequence, parent, generation)


def _inspect_rows(directory, rows, sequence, parent=None, generation=None, manifests=()):
    """Follow explicit pins only. Check both directions between the index and retained pack frames."""
    require((sequence == 1) == (parent is None) and sequence >= 1, "Expected parent")
    if generation is None:
        generation = _read_ref(directory, sequence)
    require(len(generation) == 64 and all(c in "0123456789abcdef" for c in generation), "Generation name")
    gen = _object(directory / (generation + ".gen"), b"CSREPG01", 160, int(parent is not None), pin=generation)
    require(struct.unpack_from("<QQ", gen, 16) == (sequence, 0), "Generation sequence")
    require(gen[32:64] == (bytes.fromhex(parent) if parent else bytes(32)), "Generation parent")
    root, gic, namespace = (gen[i:i + 32].hex() for i in (64, 96, 128))
    split = 64 + ROW.size * len(rows)
    body = _object(directory / (root + ".root"), b"CSROOT01", 64,
                   tail=split - 64 + CSM.size * len(manifests), pin=root)
    require(body[16:64] == struct.pack("<II40x", len(rows), len(manifests)), "Root dimensions")
    expected = sorted(rows, key=lambda row: row[2])
    require(list(ROW.iter_unpack(body[64:split])) == expected, "Pack descriptors")
    require(list(CSM.iter_unpack(body[split:])) == sorted(manifests), "CSM descriptors")
    for _, _, _, digest, size in manifests:
        require(sha256(_exact(directory / (digest.hex() + ".csm"), size)).digest() == digest, "CSM changed")
    paths = [directory / (row[2].hex() + ".pack") for row in expected]
    for path, row in zip(paths, expected, strict=True):
        require(sha256(_exact(path, row[4])).digest() == row[3], "Stored pack bytes changed")
    location_count = sum(row[5] for row in rows)
    catalog_path = directory / ("idx-" + namespace) / (gic + ".gic")
    # Each nonempty segment must contribute a row for these disjoint pack additions.
    with catalog_path.open("rb") as stream:
        raw = stream.read(96 + 112 * location_count + 1)
    _, entries = read_catalog(raw, bytes.fromhex(gic))
    projection = compare(catalog_path, paths)
    require(projection["rows"] == projection["locations"] == location_count, "Frame coverage")
    state = dict(generation=generation, sequence=sequence, root=root, catalog=gic,
                 packs=len(rows), manifests=len(manifests), locations=location_count)
    return state, catalog_path, entries


def independent(directory, packs):
    """Produce a complete genesis in Python for the reverse .NET read."""
    ordered = sorted(packs, key=lambda p: p["packId"])
    for pack in ordered:
        _pack_path(directory, pack).write_bytes(_pack_bytes(pack))
    entry, data = segment(2, ordered)
    gic = catalog([entry])
    namespace = sha256(b"independent index store").digest()
    store = directory / ("idx-" + namespace.hex())
    store.mkdir()
    (store / (entry.digest.hex() + ".gix")).write_bytes(data)
    (store / (gic[-32:].hex() + ".gic")).write_bytes(gic)
    root = seal(struct.pack("<8sHH4xI44x", b"CSROOT01", 1, 64, len(packs)) +
                b"".join(ROW.pack(*_row(p)) for p in ordered))
    (directory / (root[-32:].hex() + ".root")).write_bytes(root)
    gen = seal(struct.pack("<8sHH4xQ40x", b"CSREPG01", 1, 160, 1) + root[-32:] + gic[-32:] + namespace)
    (directory / (gen[-32:].hex() + ".gen")).write_bytes(gen)
    ref = seal(struct.pack("<8sHH4xQ8x", b"CSREF001", 1, 96, 1) + sha256(NAME.encode("ascii")).digest() + gen[-32:])
    (directory / f"ref-{NAME}.head").write_bytes(ref)


def _cmd(operation, directory, expected="-", *paths, attempts=1, cut="none"):
    args = ["dotnet", DLL, "repo-" + operation, directory, NAME, expected]
    if operation not in ("check", "reconcile"):
        args.extend([str(attempts), cut, *paths])
    return args


def _run(*args, status=0, **kwargs):
    cmd = _cmd(*args, **kwargs)
    proc = subprocess.run(cmd, capture_output=True, timeout=15)
    require(proc.returncode == status,
            f"{cmd} expected exit {status}, saw {proc.returncode}, stderr={proc.stderr!r}")
    if status == 0:
        return json.loads(proc.stdout)
    require(not proc.stdout, f"{cmd} returned partial success")
    return proc.stderr


def _matches(result, state):
    require(all(result.get(k) == v for k, v in state.items()), f"CLI {result} differs from oracle {state}")


def _cuts(base, origin, before, previous, packs, additions):
    operation = "publish" if additions else "compact"
    cuts = CUTS if additions else COMPACT_CUTS
    after_packs = packs + additions
    paths = [_pack_path(base, p) for p in additions]
    for cut in cuts:
        work = shutil.copytree(origin, base / (operation + "-" + cut))
        pin = before["generation"]
        _run(operation, work, pin, *paths, cut=cut, status=95)
        # Inspect the old generation even after a successful swap.
        old, _, _ = inspect(work, packs, before["sequence"], previous, pin)
        require(old == before, f"{cut} damaged a previous generation")
        if cut not in ("ref-swapped", "ref-synced"):
            require(_read_ref(work, before["sequence"]) == pin, f"{cut} changed ref before swap")
            reply = _run(operation, work, pin, *paths)
        else:
            reply = _run("check", work)
        state, _, entries = inspect(work, after_packs, before["sequence"] + 1, pin)
        _matches(reply, state)
        if cut == "ref-swapped":
            require(_run("reconcile", work, state["generation"])["status"] == "Current",
                    "Lost acknowledgement did not reconcile to the new ref")
        if operation == "compact":
            require(state["root"] == before["root"] and all(e.level > 0 for e in entries),
                    f"{cut} changed retained packs or did not merge deltas")


def _race(base, origin, first, packs):
    root = shutil.copytree(origin, base / "race")
    parent = first["generation"]
    paths = [_pack_path(base, p) for p in packs[1:]]
    with ExitStack() as stack:
        cmds = [_cmd("publish", root, parent, p) for p in paths] + [_cmd("check", root, parent)]
        children = [stack.enter_context(subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE))
                    for cmd in cmds]
        try:
            results = [child.communicate(timeout=15) for child in children]
        finally:
            for child in children:
                if child.poll() is None:
                    child.kill()
    codes = [p.returncode for p in children[:2]]
    require(sorted(codes) == [0, 3] and children[2].returncode == 0, f"Writer race {codes}: {results}")
    _matches(json.loads(results[2][0]), first)
    winner = codes.index(0)
    second, _, _ = inspect(root, [packs[0], packs[1 + winner]], 2, parent)
    _matches(json.loads(results[winner][0]), second)
    reply = _run("publish", root, parent, paths[1 - winner], attempts=4)
    require(reply["rebases"] >= 1, "Stale retry did not rebase")
    third, _, _ = inspect(root, packs, 3, second["generation"])
    _matches(reply, third)
    _matches(_run("check", root), third)
    _matches(_run("check", root, parent), first)
    require(_run("reconcile", root, parent)["status"] == "Historical", "Lost the pinned ancestor")
    return dict(winners=codes.count(0), rebases=reply["rebases"], locations=third["locations"])


def _recovery(base, origin, before, parent, packs):
    pin = before["generation"]
    for fault in ("missing", "corrupt", "catalog"):
        root = shutil.copytree(origin, base / fault)
        _, path, entries = inspect(root, packs[:2], 2, parent)
        damaged = path if fault == "catalog" else path.with_name(entries[0].digest.hex() + ".gix")
        if fault == "corrupt":
            data = bytearray(damaged.read_bytes())
            data[64] ^= 1
            damaged.write_bytes(data)
        else:
            damaged.unlink()
        # A valid orphan must not be discovered by listing the repository.
        _pack_path(root, packs[2]).write_bytes(_pack_bytes(packs[2]))
        _run("check", root, status=1)
        require(_read_ref(root, 2) == pin, "Verification changed the ref")
        reply = _run("rebuild", root, pin)
        after, _, _ = inspect(root, packs[:2], 3, pin)
        require(after["root"] == before["root"], "Recovery changed the pack set")
        _matches(reply, after)
        _matches(_run("check", root), after)
    root = shutil.copytree(origin, base / "pack-loss")
    _pack_path(root, packs[0]).unlink()
    _run("rebuild", root, pin, status=1)
    require(_read_ref(root, 2) == pin, "Recovery silently discarded a retained pack")


def _manifest_cut(base, origin, before, previous):
    folder = REPO / "tests/ChunkShift.Tests/Fixtures/CsmV1"
    path = folder / "one-entry-sha256-no-bidx.csm"
    vector = json.loads((folder / "vectors.json").read_text())["vectors"][path.name]
    data = _exact(path, vector["physicalLength"])
    manifest = (2, 0, bytes.fromhex(vector["manifestId"]), sha256(data).digest(), len(data))
    pack = encode("golden", 2, b"D" * 32, [(b"hello chunkshift csm fixture", None)])
    source = _pack_path(base, pack)
    source.write_bytes(_pack_bytes(pack))
    work = shutil.copytree(origin, base / "manifest")
    parent = before["generation"]
    _run("publish", work, parent, source, path, cut="manifest-installed", status=95)
    _matches(_run("check", work), before)
    reply = _run("publish", work, parent, source, path)
    rows = [_row(previous), _row(pack)]
    after, _, _ = _inspect_rows(work, rows, 2, parent, manifests=[manifest])
    _matches(reply, after)
    reply = _run("rebuild", work, after["generation"])
    rebuilt, _, _ = _inspect_rows(work, rows, 3, after["generation"], manifests=[manifest])
    _matches(reply, rebuilt)
    require(rebuilt["root"] == after["root"], "Recovery changed the CSM pin")
    _matches(_run("check", work), rebuilt)
    return dict(cut="manifest-installed", manifestId=vector["manifestId"], root=rebuilt["root"])


def check_contention():
    """Simultaneously submit six distinct packs and two maintenance operations from one pin."""
    with tempfile.TemporaryDirectory() as temp:
        base = Path(temp)
        root = base / "repo"
        root.mkdir()
        packs = [encode(f"writer-{i}", 2, bytes([i]) * 32, [(b"common", None), (bytes([i]), None)])
                 for i in range(8)]
        paths = [_pack_path(base, p) for p in packs]
        for path, pack in zip(paths, packs, strict=True):
            path.write_bytes(_pack_bytes(pack))
        first = _run("publish", root, "-", paths[0])
        basis = _run("publish", root, first["generation"], paths[1])
        pin = basis["generation"]
        requests = [("publish", root, pin, path) for path in paths[2:]]
        requests.extend([("rebuild", root, pin), ("compact", root, pin)])
        with ThreadPoolExecutor(max_workers=9) as pool:
            writers = [pool.submit(_run, *request, attempts=16) for request in requests]
            reader = pool.submit(_run, "check", root, pin)
            results = [job.result() for job in writers]
            old, _, _ = inspect(root, packs[:2], 2, first["generation"], pin)
            _matches(reader.result(), old)

        # Compaction can be a no-op if a concurrent rebuild removed all deltas.
        live = _run("check", root)
        changed = sorted((r for r in results if r["changed"]), key=lambda r: r["sequence"])
        require([r["sequence"] for r in changed] == list(range(3, live["sequence"] + 1)),
                "Lost update or duplicate successor")
        require(all(r["changed"] for r in results[:-1]), "Dropped an addition or rebuild")
        require(all(_run("reconcile", root, r["generation"])["status"] in ("Current", "Historical")
                    for r in results), "An accepted generation left the lineage")
        expected, _, _ = inspect(root, packs, live["sequence"], changed[-2]["generation"])
        _matches(live, expected)
        return dict(initial=2, final=live["sequence"], packs=live["packs"], locations=live["locations"],
                    rebases=[r["rebases"] for r in results])


def check_packs(source):
    """Optional real inputs from the two small #144 scale profiles, with fixed source digests."""
    from v1_segments import INPUT, pack_fingerprint

    with tempfile.TemporaryDirectory() as temp:
        directory = Path(temp)
        rows, results = [], []
        parent = None
        steps = (("publish", "mixed"), ("publish", "blake"), ("compact", None), ("rebuild", None))
        for seq, (operation, profile) in enumerate(steps, 1):
            paths = []
            if profile:
                paths = [source / profile / f"{i}.pack" for i in range(PROFILES[profile][0])]
                require(pack_fingerprint(paths) == INPUT[profile], "Unexpected source corpus")
                for path in paths:
                    with path.open("rb") as stream:
                        d = verify(stream).descriptor
                    rows.append((d.suite, 0, d.pack_id, d.digest, d.physical, d.count))
            reply = _run(operation, directory, parent or "-", *paths)
            state, _, entries = _inspect_rows(directory, rows, seq, parent)
            _matches(reply, state)
            if seq > 2:
                require(state["root"] == results[1]["root"] and all(e.level > 0 for e in entries),
                        "Maintenance changed membership or retained an L0")
            results.append(state)
            parent = state["generation"]
        _matches(_run("check", directory, results[0]["generation"]), results[0])
        _matches(_run("check", directory), results[-1])
        return results


def check():
    packs = fixtures()
    with tempfile.TemporaryDirectory() as temp:
        base = Path(temp)
        for p in packs:
            _pack_path(base, p).write_bytes(_pack_bytes(p))
        other = base / "reverse"
        other.mkdir()
        independent(other, packs[:2])
        external, _, _ = inspect(other, packs[:2], 1)
        _matches(_run("check", other), external)
        origin = base / "origin"
        origin.mkdir()
        reply = _run("publish", origin, "-", _pack_path(base, packs[0]))
        first, _, _ = inspect(origin, packs[:1], 1)
        _matches(reply, first)
        _cuts(base, origin, first, None, packs[:1], packs[1:2])
        report = shutil.copytree(origin, base / "report")
        error = _run("publish", report, first["generation"], _pack_path(base, packs[1]),
                     cut="fail-report", status=4)
        committed, _, _ = inspect(report, packs[:2], 2, first["generation"])
        require(committed["generation"].encode() in error, "Reporting error lost the accepted pin")
        require(_run("reconcile", report, committed["generation"])["status"] == "Current",
                "Committed generation not found after reporting failure")
        manifest = _manifest_cut(base, origin, first, packs[0])
        race = _race(base, origin, first, packs)
        parent = first["generation"]
        reply = _run("publish", origin, parent, _pack_path(base, packs[1]))
        second, _, entries = inspect(origin, packs[:2], 2, parent)
        _matches(reply, second)
        require(any(e.level == 0 for e in entries), "Expected an overlapping delta")
        _cuts(base, origin, second, parent, packs[:2], [])
        _recovery(base, origin, second, parent, packs)
        return dict(reverse=external, manifest=manifest, publicationCuts=CUTS, compactionCuts=COMPACT_CUTS,
                    race=race, reportReconciled=True, recovered=["missing GIX", "corrupt GIX", "missing GIC"], packLossRejected=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--packs", type=Path, help="Also check the #144 mixed and blake profiles")
    parser.add_argument("--contend", action="store_true", help="Race writers, maintenance and a reader")
    args = parser.parse_args()
    result = check()
    if args.contend:
        result["contention"] = check_contention()
    if args.packs:
        result["real"] = check_packs(args.packs)
    print(json.dumps(result, indent=2))
