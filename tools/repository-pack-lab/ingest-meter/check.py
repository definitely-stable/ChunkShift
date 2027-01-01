"""Independent accounting and optional physical replay of REPO-INGEST-005."""
from array import array
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from v1_pack_verifier import Descriptor, verify

SIZE, COUNT, CAP = 65536, 256, 32
PHYSICAL = (SIZE + 60) * CAP + 168
ORDER = [(name, suite, unique) for suite in (2, 1)
         for unique in (256, 64) for name in ("plain", "timed")]
ORDER += ORDER[::-1]


def require(test, message):
    if not test:
        raise ValueError(message)


def hexadecimal(value):
    return bool(re.fullmatch("[0-9a-f]{64}", value))


def physical(root, row):
    files = {item.name for item in root.iterdir()}
    require(files == {p["id"] + ".pack" for p in row["packs"]}, "non-pack file or missing output")
    for number, p in enumerate(row["packs"]):
        expected = Descriptor(row["code"], bytes.fromhex(p["id"]), bytes.fromhex(p["digest"]), PHYSICAL, CAP)
        path = root / (p["id"] + ".pack")
        require(path.is_file() and not path.is_symlink() and path.stat().st_size == PHYSICAL, "physical input")
        with path.open("rb") as source:
            result = verify(source, expected=expected)
            require(result.matched_expected_descriptor and len(result.frames) == CAP, "verified descriptor")
            for j, frame in enumerate(result.frames):
                require(frame.ordinal == j and frame.encoding == 0 and frame.stored == frame.raw == SIZE
                        and frame.offset == 64 + SIZE * j, "raw extent")
                start = (number * CAP + j) * SIZE
                expected_frame = array('I', range(start, start + SIZE, 4))
                if sys.byteorder == "big":
                    expected_frame.byteswap()
                source.seek(frame.offset)
                require(source.read(SIZE) == expected_frame.tobytes(), "fixture body")


def check_row(row, index):
    build, code, unique = ORDER[index]
    require((row["build"], row["code"], row["unique"]) == (build, code, unique), "cell order")
    require(row["ordinal"] == index and row["exit"] == 0, "missing or failed")
    require(all(type(row[k]) is int and row[k] > 0 for k in ("allocated", "wallNs", "cpuNs", "rss")),
            "time or footprint")
    for k in ("calls", "bytes", "times"):
        require(len(row[k]) == 3 and all(type(x) is int and x >= 0 for x in row[k]), k)
    n = unique // CAP
    require(row["Peak"] == PHYSICAL * n and row["Temp"] == 0 and row["Moves"] == n, "staging")
    require(len(row["packs"]) == n and len({p["id"] for p in row["packs"]}) == n, "pack count")
    for pack in row["packs"]:
        require(pack["frames"] == CAP and pack["length"] == PHYSICAL and
                hexadecimal(pack["id"]) and hexadecimal(pack["digest"]), "descriptor")
    if build == "timed":
        calls = COUNT + 2 * unique
        require(row["calls"][0] == calls and min(row["calls"]) > 0, "hash operations")
        require(row["bytes"] == [SIZE * calls, n * PHYSICAL, 2 * n * PHYSICAL], "hash coverage")
        require(row["overhead"] > 0 and min(row["times"]) > 0 and sum(row["times"]) <= row["cpuNs"],
                "clock accounting")
    else:
        require(row["overhead"] == 0 and not any(row["bytes"] + row["times"] + row["calls"]), "plain")


def audit(doc, cells=None):
    require(hexadecimal(doc["sources"]) and re.fullmatch(r"[a-f0-9]{40}", doc["revision"])
            and re.fullmatch(r"REPO-INGEST-005/RUN-[0-9]{8}-[0-9]{3}-" +
                             doc["revision"][:7] + r"-linux-x64", doc["run"]), "run pin")
    require(set(doc["binaries"]) == {"plain", "timed"} and
            all(set(b) == {"ChunkShift", "ChunkShift.Repository", "ChunkShift.Repository.PackLab"}
                and all(map(hexadecimal, b.values())) for b in doc["binaries"].values()), "build pins")
    require(doc["binaries"]["plain"]["ChunkShift.Repository"] !=
            doc["binaries"]["timed"]["ChunkShift.Repository"], "distinct builds")
    require(len(doc["cells"]) == len(ORDER), "incomplete matrix")
    for i, row in enumerate(doc["cells"]):
        check_row(row, i)
        if cells:
            physical(cells / str(i) / "measured", row)


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        raise SystemExit("usage: check.py RESULTS.json [CELLS]")
    data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    replay = Path(sys.argv[2]) if len(sys.argv) == 3 else None
    audit(data, replay)
    print(f"PASS {len(ORDER)} cells, physical replay = {replay is not None}")
