"""Verify the frozen research checkouts and file inventory without running their programs."""
import argparse
import csv
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
BASE = "4a7ffea36137d0c04a7ebb6372f7ecfded7e7b8c"


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def require(value, message):
    if not value:
        raise ValueError(message)


def verify(repeat):
    sources = dict(csv.reader((HERE / "sources.tsv").read_text().splitlines(), delimiter="\t"))
    require(len(sources) == 13, "source count")
    for revision in sources.values():
        git("merge-base", "--is-ancestor", revision, "HEAD")
        git("merge-base", "--is-ancestor", BASE, revision)
    research = sources["research"]
    touched = set(git("diff", "--name-only", BASE, research).splitlines())
    rows = list(csv.DictReader((HERE / "paths.tsv").read_text().splitlines(), delimiter="\t"))
    require(len(rows) == len(touched) == 148, "research path count")
    require(touched == {r["path"] for r in rows}, "research path set")
    tree = {p: h.split()[2] for h, p in (line.split("\t") for line in
            git("ls-tree", "-r", research).splitlines())}
    for r in rows:
        require(tree.get(r["path"]) == r["research_blob"] and r["disposition"], r["path"])
    changes = git("diff", "--name-only", research, "HEAD").splitlines()
    require(all((ROOT / x).is_relative_to(HERE) for x in changes), "non-archive edit")
    entries = (HERE / "SHA256SUMS").read_text().splitlines()
    require(len(entries) == 7, "archive count")
    jobs = 0
    for line in entries:
        digest, member = line.split("  ", 1)
        path = ROOT / member
        require(sha256(path.read_bytes()).hexdigest() == digest, member)
        with zipfile.ZipFile(path) as archive:
            require(archive.testzip() is None, member)
            names = archive.namelist()
            require(len(set(names)) == len(names), "duplicate member")
            count = sum(x.endswith("/spec.json") for x in names)
            jobs += count
        if repeat and count:
            subprocess.run([sys.executable, "-B", "benchmarks/core012/evidence.py",
                            member, "--repeat"], cwd=ROOT, check=True)
    require(jobs == 49, "hosted and local jobs")
    print(f"verified {len(sources)} revisions, {len(touched)} paths, {len(entries)} archives, {jobs} jobs")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeat", action="store_true", help="Run the historical statistical evaluator")
    verify(parser.parse_args().repeat)
