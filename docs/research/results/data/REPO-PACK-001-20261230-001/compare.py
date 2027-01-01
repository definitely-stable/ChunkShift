"""Cross-engine check for the paired Linux x64 runs, after audit.py."""
import gzip
import hashlib
import json
from pathlib import Path
import sys


def require(condition, label):
    if not condition:
        raise ValueError(f"Unmatched {label}")


def load(folder, engine):
    metadata = json.loads((folder / "manifest.json").read_text())
    require(metadata["engine"] == engine, "engine")
    with (folder / "raw.jsonl.gz").open("rb") as stream:
        require(hashlib.file_digest(stream, "sha256").hexdigest() == metadata["raw_sha256"], "raw digest")
    return metadata


def records(folder):
    with gzip.open(folder / "raw.jsonl.gz", "rt", encoding="utf-8") as lines:
        for line in lines:
            yield json.loads(line)


def shape(data):
    path = data["Path"]
    write = path["Write"]
    # Every process chooses fresh physical pack IDs.
    return [
        path["SourceSha256"], write["Counts"], write["ZstdFrames"], write["EncodeAttempts"],
        write["StoredBytes"], write["PhysicalBytes"],
        sorted([r["Method"], r["Requested"], r["Fetched"], r["Decoded"], r["ZstdOutput"],
                r["Decodes"], r["PacksTouched"], r["OpenRangeBytes"], r["ProbeSha256"],
                r["RestoreSha256"], r["RestoreDecoded"], r["RestoreDecodes"]] for r in path["Reads"]),
        sorted([t["Copy"], t["Frames"], t["PhysicalBytes"], t["SourceDecodes"], t["Decodes"],
                t["Encodes"], t["CopiedFrames"], t["CopiedBytes"], t["VerifyDecodes"]]
               for t in path["Transfers"]),
    ]


def controls(row):
    # Compare per-call digests. Execution order and batch lengths can differ.
    return sorted([c["Operation"], c["Variant"], c["Frames"], c["Bytes"],
                   c["Result"] // c["Repeats"]] for c in row["Micro"])


def workloads(row):
    return row["Workloads"]


def compare(jit, aot):
    first, second = load(jit, "jit"), load(aot, "aot")
    for key in ("head", "mode", "sections", "definition_sha256", "binary_corpus", "providers", "rid", "seeds"):
        require(first[key] == second[key], key)
    signature = hashlib.sha256()
    count = paths = access = reads = 0
    inputs = replays = 0
    for left, right in zip(records(jit), records(aot), strict=True):
        spec = left["spec"]
        require(spec == right["spec"], "schedule")
        kind = spec[0]
        if kind == "micro":
            project = controls
        elif kind == "prepare":
            inputs = len(left["data"]["Workloads"]["Inputs"])
            replays = len(left["data"]["Workloads"]["Replays"])
            project = workloads
        else:
            project = shape
            paths += 1
            for read in left["data"]["Path"]["Reads"]:
                access += 1
                reads += len(read["RandomTicks"])
        expected = project(left["data"])
        require(expected == project(right["data"]), spec)
        signature.update((json.dumps([spec, expected], separators=(",", ":"), sort_keys=True) + "\n").encode())
        count += 1
    return dict(records=count, inputs=inputs, replayImages=replays, filesOrPaths=paths,
                accessSamples=access, individualProbes=reads, commonProjectionSha256=signature.hexdigest())


if __name__ == "__main__":
    print(json.dumps(compare(*map(Path, sys.argv[1:])), indent=2))
