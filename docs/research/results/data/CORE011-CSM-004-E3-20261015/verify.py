"""Verify the frozen E3 research tree with Python and Git. No extraction."""
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import zipfile


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]


def require(condition, label):
    if not condition:
        raise ValueError(label)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def verify_baseline(archive, compact):
    rounds = 0
    for name in archive.namelist():
        cell = re.fullmatch(r"(1|384)-w(1|16)\.json", name)
        if not cell:
            continue
        data = json.loads(archive.read(name))
        replicate = int(re.search(r"-r([01])-linux", data["runId"])[1])
        size, workers = map(int, cell.groups())
        row, = [r for r in compact["rows"] if (r["replicate"], r["sizeMiB"], r["workers"]) ==
                (replicate, size, workers)]
        require(data["workers"] == workers and len(data["samples"]) == row["rounds"] == 8, name)
        for i, sample in enumerate(data["samples"]):
            for field in ("allocatedBytesPerOperation", "cpuMs", "wallMs", "gcPauseMs"):
                value = sample[field]
                if field == "allocatedBytesPerOperation":
                    require(value == sample["allocatedBytes"] / sample["operations"], name)
                require(abs(value - row[field + "Rounded3"][i]) <= 0.000500001, (name, field, i))
            require(sample["gen2"] == row["gen2Collections"][i], (name, i))
            require(1 <= sample["maxActiveReaders"] <= workers, name)
            rounds += 1
    return rounds


def main():
    heads = (HERE / "heads.tsv").read_text().splitlines()
    require(len(heads) == 14, "lineage")
    for line in heads:
        _, sha, base, _ = line.split("\t")
        for older, newer in ((base, sha), (sha, "HEAD")):
            subprocess.run(["git", "merge-base", "--is-ancestor", older, newer], check=True, cwd=ROOT)

    controls = ROOT / "benchmarks/experiments"
    contract = json.loads((controls / "core011-csm-e3-reader-contract.v1.json").read_bytes())
    require(contract["decisionRunsAllowed"] is False and contract["budgetsLocked"] is False, "R0")
    manifest = json.loads((HERE / "e3-archives.json").read_bytes())
    require(len({item["sha256"] for item in manifest}) == len(manifest) == 16, "ZIP set")
    require(len({item["run"] for item in manifest}) == 6, "run count")
    bytes_read = files = csms = rounds = 0
    for item in manifest:
        name = item["stored"]
        require(re.fullmatch(r"archives/artifact-[0-9]+\.zip", name), name)
        path = HERE / name
        sha = item["sha256"]
        require(path.stat().st_size == item["size"] and digest(path.read_bytes()) == sha, name)
        report = (ROOT / item["reported"]).read_text(encoding="utf-8")
        require(sha in report and str(item["run"]) in report, item["reported"])
        record, = [p for p in controls.glob("core011-csm-e3*.json") if sha in p.read_text(encoding="utf-8")]
        evidence = record.read_bytes()
        bytes_read += item["size"]
        with zipfile.ZipFile(path) as archive:
            require(len(set(archive.namelist())) == len(archive.infolist()), name)
            require(sum(f.file_size for f in archive.infolist()) < 64 << 20, name)
            require(archive.testzip() is None, name)
            recorded = set()
            for f in archive.infolist():
                parts = PurePosixPath(f.filename)
                require(not parts.is_absolute() and ".." not in parts.parts and "\\" not in f.filename, name)
                files += not f.is_dir()
                if parts.suffix == ".json":
                    content = archive.read(f)
                    json.loads(content)
                    recorded.update(re.findall(rb"[a-f0-9]{64}", content))
            for f in archive.infolist():
                if f.filename.endswith(".csm"):
                    computed = digest(archive.read(f)).encode()
                    require(computed in recorded, (name, f.filename))
                    if item["pr"] != 346:
                        require(computed in evidence, (record.name, f.filename))
                    csms += 1
            if item["pr"] == 346:
                rounds += verify_baseline(archive, json.loads(evidence))
    require((bytes_read, files, csms, rounds) == (2595686, 452, 44, 64), (bytes_read, files, csms, rounds))
    print("14 heads, 6 runs, 16 ZIPs,", files, "files,", csms, "CSMs,", rounds, "baseline rounds verified")


if __name__ == "__main__":
    main()
