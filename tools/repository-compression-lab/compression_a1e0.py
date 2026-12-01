"""Hosted source-locked version reachability; no candidate repack or timings."""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys

from compression_a0 import LAB, ROOT, INGEST, PROJECT, DLL, prepare, digest, require
from compression_a1b import strict_json

VERSIONS = ("8.0.0", "8.0.1")
FAMILIES = {"win-versioned": "win-x64", "linux-versioned": "linux-x64"}
SUITES = ("sha256", "blake3")
PHASE = "A1E0_VERSION_STREAM_REACHABILITY_ONLY"


def split_versions(sources, replay, family, rid, target):
    """Split only at locked version boundaries; independently rehash every member."""
    result = {}
    with (sources / replay["corpora"][family]["file"]).open("rb") as source:
        for version in VERSIONS:
            assets = [a for a in replay["assets"] if a["version"] == version and a["rid"] == rid]
            require(len(assets) == 1, "version asset")
            members = assets[0]["members"]
            require(0 < len(members) <= 4096, "member inventory")
            path = target / f"{family}-{version}.bin"
            total, h = 0, hashlib.sha256()
            with path.open("xb") as out:
                for m in members:
                    remaining = m["bytes"]
                    mh = hashlib.sha256()
                    require(type(remaining) is int and 0 <= remaining <= 128 * 1048576, "member bound")
                    while remaining:
                        block = source.read(min(remaining, 1048576))
                        require(bool(block), "member truncation")
                        out.write(block)
                        h.update(block)
                        mh.update(block)
                        total += len(block)
                        remaining -= len(block)
                    require(mh.hexdigest() == m["sha256"], "member digest")
            require(0 < total <= 128 * 1048576 and path.stat().st_size == total
                    and digest(path) == h.hexdigest(), "version extent")
            result[version] = dict(path=path, bytes=total, sha256=h.hexdigest(), member_count=len(members))
        require(not source.read(1), "unconsumed combined stream")
    return result


def verify_trace(row, source, suite):
    require(row["suite"] == suite and row["source_sha256"] == source["sha256"]
            and row["logical_bytes"] == source["bytes"], "trace identity")
    packs = row["packs"]
    require(0 < len(packs) <= 32 and [p["Ordinal"] for p in packs] == list(range(len(packs))), "pack geometry")
    frames = {}
    for p in packs:
        require(0 < len(p["Frames"]) <= 8192, "frame cap")
        raw = 0
        for f in p["Frames"]:
            key, n = f["Key"], f["Length"]
            require(isinstance(key,str) and len(key)==64 and bytes.fromhex(key).hex()==key
                    and key not in frames and type(n) is int and 0 < n <= 262144, "frame identity")
            frames[key] = (p["Ordinal"], n)
            raw += n
        require(p["PhysicalBytes"] == raw + 168 + 68 * len(p["Frames"]), "physical extent")
    require(row["raw_physical_bytes"] == sum(p["PhysicalBytes"] for p in packs)
            and row["unique_bytes"] == sum(n for _, n in frames.values()), "raw ledger")
    seen = {}
    whole = hashlib.sha256()
    logical = 0
    with source["path"].open("rb") as stream:
        require(0 < len(row["occurrences"]) <= source["bytes"] // 16384 + 2, "occurrence cap")
        for o in row["occurrences"]:
            key, n = o["Key"], o["Length"]
            require(frames[key] == (o["Pack"], n), "occurrence location")
            body = stream.read(n)
            h = hashlib.sha256(body).hexdigest()
            require(len(body) == n and h == o["Sha256"] and (suite != "sha256" or h == key), "independent slice")
            require(key not in seen or seen[key] == (n, h), "identity collision")
            seen[key] = (n,h)
            logical += n
            whole.update(body)
        require(not stream.read(1), "unconsumed version bytes")
    require(logical == source["bytes"] and whole.hexdigest() == source["sha256"]
            and set(seen) == set(frames), "full version restoration")
    return seen


def reachability(old, new):
    common = set(old) & set(new)
    require(all(old[k] == new[k] for k in common), "shared key different raw bytes")
    removed, added = set(old) - common, set(new) - common
    return dict(shared_chunks=len(common), removed_chunks=len(removed), added_chunks=len(added),
                shared_bytes=sum(old[k][0] for k in common), removed_bytes=sum(old[k][0] for k in removed),
                added_bytes=sum(new[k][0] for k in added)), common


def group_geometry(old, live, lane):
    bound = 1048576 if lane == "C3" else 262144
    groups = []
    for p in old["packs"]:
        current, size = [], 0
        def flush():
            nonlocal current, size
            if current:
                alive = [f for f in current if f["Key"] in live]
                live_bytes = sum(f["Length"] for f in alive)
                groups.append(dict(pack=p["Ordinal"], ordinal=len(groups), chunks=len(current),
                    raw_bytes=size, live_chunks=len(alive), live_bytes=live_bytes,
                    members=[f["Key"] for f in current]))
                current, size = [], 0
        for f in p["Frames"]:
            if current and (lane == "C1" or f["Length"] > bound - size):
                flush()
            current.append(f)
            size += f["Length"]
        flush()
    full = [g for g in groups if g["live_chunks"] == g["chunks"]]
    mixed = [g for g in groups if 0 < g["live_chunks"] < g["chunks"]]
    dead = [g for g in groups if g["live_chunks"] == 0]
    require(sum(g["raw_bytes"] for g in groups) == old["unique_bytes"], "group raw coverage")
    return dict(lane=lane, groups=len(groups), full_groups=len(full), partial_groups=len(mixed),
        dead_groups=len(dead), live_bytes=sum(g["live_bytes"] for g in groups),
        copy_full_raw_bytes=sum(g["raw_bytes"] for g in full),
        hybrid_rewrite_raw_bytes=sum(g["live_bytes"] for g in mixed),
        hybrid_decode_raw_bytes=sum(g["raw_bytes"] for g in mixed),
        keep_dead_raw_bytes=sum(g["raw_bytes"]-g["live_bytes"] for g in mixed), geometry=groups)


def main():
    require(os.getenv("GITHUB_ACTIONS") == "true", "hosted only")
    output = Path(sys.argv[1]).resolve()
    require(output != ROOT and ROOT not in output.parents, "output outside checkout")
    output.mkdir(parents=True, exist_ok=False)
    evidence = output / "evidence"
    evidence.mkdir()
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()
    require(not git("status","--porcelain"), "dirty checkout")
    head = git("rev-parse","HEAD")
    lane = sys.argv[2]
    machine = platform.machine().lower()
    require((lane=="windows-2025" and platform.system()=="Windows" and machine in ("amd64","x86_64"))
            or (lane=="ubuntu-24.04" and platform.system()=="Linux" and machine=="x86_64")
            or (lane=="ubuntu-24.04-arm" and platform.system()=="Linux" and machine in ("aarch64","arm64")),
            "host identity")
    lock_path = INGEST / "holdout-lock.json"
    lock = strict_json(lock_path.read_text(encoding="utf-8"))
    now = dt.datetime.now(dt.timezone.utc)
    run_id = f"REPO-COMP-001/RUN-{now:%Y%m%d}-{os.environ['GITHUB_RUN_ID']}{os.environ['GITHUB_RUN_ATTEMPT']}-{head[:12]}-{lane}"
    fingerprints = [p for p in LAB.iterdir() if p.is_file()] + [lock_path, INGEST/"prepare_holdout.py",
        ROOT/"Directory.Packages.props", ROOT/"docs/benchmarks/REPO-COMP-001-A1E0-PROTOCOL.md",
        ROOT/".github/workflows/repository-compression-a1e0.yml"]
    manifest = dict(experiment="REPO-COMP-001",phase=PHASE,head=head,run_id=run_id,lane=lane,
        arch=machine,host=platform.platform(),started_utc=now.isoformat(),
        runtime=subprocess.check_output(["dotnet","--info"],text=True),
        fingerprints={p.relative_to(ROOT).as_posix():digest(p) for p in fingerprints})
    (evidence/"manifest.json").write_text(json.dumps(manifest,indent=2),encoding="utf-8")
    subprocess.run(["dotnet","build",str(PROJECT),"-c","Release"],cwd=ROOT,check=True)
    sources = output/"sources"
    prepare(sources,lock)
    replay = strict_json((sources/"holdout-preflight.json").read_text(encoding="utf-8"))
    shutil.copyfile(sources/"holdout-preflight.json",evidence/"replay.json")
    target = output/"versions"
    target.mkdir()
    reports = []
    for family,rid in FAMILIES.items():
        versions = split_versions(sources,replay,family,rid,target)
        traces = {}
        for suite in SUITES:
            verified, records = {}, {}
            for version,source in versions.items():
                tag = f"{family}-{version}-{suite}"
                child = subprocess.run(["dotnet",str(DLL),"--compression-a1e-trace",suite,str(source["path"]),
                    source["sha256"],str(output/"private")],cwd=ROOT,capture_output=True,text=True,timeout=300)
                (evidence/(tag+".stdout")).write_text(child.stdout,encoding="utf-8")
                (evidence/(tag+".stderr")).write_text(child.stderr,encoding="utf-8")
                require(child.returncode==0 and not child.stderr.strip(), "trace child "+tag)
                rows = child.stdout.splitlines()
                require(len(rows)==1,"one trace")
                row = strict_json(rows[0])
                verified[version] = verify_trace(row,source,suite)
                records[version] = row
                require(digest(source["path"]) == source["sha256"], "postflight")
            summary,live = reachability(verified[VERSIONS[0]],verified[VERSIONS[1]])
            require(summary["shared_chunks"]>0 and summary["removed_chunks"]>0 and summary["added_chunks"]>0,
                    "real version turnover coverage")
            group_rows = [group_geometry(records[VERSIONS[0]],live,l) for l in ("C1","C2","C3")]
            require(all(g["live_bytes"] == summary["shared_bytes"] for g in group_rows),"live bytes")
            reports.append(dict(family=family,suite=suite,versions={v:{k:x for k,x in s.items() if k!="path"}
                for v,s in versions.items()},reachability=summary,groups=group_rows))
            # SHA256 and BLAKE3 must describe identical version byte geometry.
            traces[suite] = [[(o["Length"],o["Sha256"],o["Pack"]) for o in records[v]["occurrences"]] for v in VERSIONS]
        require(traces["sha256"] == traces["blake3"],"cross-suite occurrence geometry")
    require(len(reports)==4,"trace report matrix")
    (evidence/"reachability.json").write_text(json.dumps(dict(phase=PHASE,reports=reports),indent=2),encoding="utf-8")
    files = sorted(p for p in evidence.iterdir() if p.is_file())
    (evidence/"complete.json").write_text(json.dumps(dict(run_id=run_id,phase=PHASE,traces=8,
        reports=4,group_rows=12,files={p.name:digest(p) for p in files}),indent=2),encoding="utf-8")
    print("8 independently checked version traces; 4 reachability reports; 12 group geometries")


if __name__ == "__main__":
    main()
