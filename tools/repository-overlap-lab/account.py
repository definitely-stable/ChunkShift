"""Post-hoc accounting for a previously verified local capture. No cleanup authority."""

from collections import Counter
import gzip
from hashlib import sha256
import json
from pathlib import Path
import struct
import sys

from capture import digest, require
from check import audit
from v1_segment_oracle import read_catalog


def account(directory):
    root = directory / "store"
    record = directory / "record.json.gz"
    data = json.loads(gzip.decompress(record.read_bytes()))
    audit(data)
    snaps, oracle = data["snapshots"], data["oracle"]
    require(oracle["exact"] == "PASS", "Independent replay required")
    files = snaps["clean"]["files"]
    suffixes = (".gen", ".root", ".gic", ".gix", ".csm")
    immutable = {k for k in files if Path(k).suffix in suffixes}
    require(immutable == {k for k in snaps["before"]["files"] if Path(k).suffix in suffixes},
            "Unexpected immutable file set")
    require(all(files[k] == snaps["before"]["files"][k] == (root / k).stat().st_size for k in immutable),
            "Immutable size drift")
    accepted = {data["seed"]["outcome"]["csmSha256"] + ".csm"}
    for state in oracle["catalogs"][:-1]:
        name = state["generation"] + ".gen"
        image = (root / name).read_bytes()
        require(sha256(image[:-32]).hexdigest() == state["generation"], "Generation drift")
        namespace = f"idx-{image[128:160].hex()}/"
        catalog = namespace + state["catalog"] + ".gic"
        _, entries = read_catalog((root / catalog).read_bytes(), bytes.fromhex(state["catalog"]))
        accepted.update([name, state["root"] + ".root", catalog])
        accepted.update(namespace + entry.digest.hex() + ".gix" for entry in entries)
    require(accepted <= immutable, "Accepted metadata missing")
    outside = Counter()
    for path in immutable - accepted:
        outside[Path(path).suffix] += files[path]

    # Compare complete stored payload slices before and after each filter.
    groups = {}
    copied = 0
    for path in snaps["before"]["files"]:
        if not path.endswith(".ack"):
            continue
        name = Path(path).stem
        operation, attempt = path.split("/")[0].rsplit("-", 1)
        p = directory / "installed" / (name + ".pack")
        raw, count = p.read_bytes(), oracle["packs"][name]["count"]
        require(sha256(raw).hexdigest() == oracle["packs"][name]["sha256"], "Archived pack drift")
        start = len(raw) - 104 - 60 * count
        groups.setdefault(operation, {})[attempt] = raw, start
    require(len(groups) == data["writers"], "Missing writer receipt group")
    for group in groups.values():
        raw, start = group.pop("00")
        require("01" in group, "Missing first replacement")
        for attempt, (filtered, end) in group.items():
            # Source order is 0–6, 508 shared new keys (or all 1,024),
            # the optional 516 private keys, then the remaining old key 7.
            first = {"01": 7, "02": 515}[attempt]
            left = struct.unpack_from("<Q", raw, start + 24 * first)[0]
            right = struct.unpack_from("<Q", raw, start + 24 * 1031)[0]
            require(filtered[64:end] == raw[left:right], "Stored bytes changed during filtering")
            copied += end - 64
    return dict(runId=data["runId"], recordSha256=digest(record), acceptedBytes=sum(files[p] for p in accepted),
                outsideBySuffix=dict(sorted(outside.items())), copiedStoredBytes=copied)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("Pass one or more already verified capture directories.")
    print(json.dumps([account(Path(arg)) for arg in sys.argv[1:]], indent=2, sort_keys=True))
