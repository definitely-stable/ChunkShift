"""Independent byte/geometry checks for the REPO-REMOTE-004 TCP screen."""
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/reference"))
import fastcdc_reference as cdc

NAMES = "local single single4 merge batch batch4 primary cover mixed prefer throttle".split()
METRICS = ("bytes occurrences keys seed cache packs candidates selected ranges local_reads local_bytes "
           "gets connections entity retries payload verified opened reorder first total cpu allocated").split()


def require(value, message):
    if not value:
        raise ValueError(message)


@lru_cache(maxsize=1)
def source():
    data = bytearray(12 << 20)
    for offset in range(0, len(data), 32):
        if offset // 4096 % 4 != 3:
            data[offset:offset+32] = sha256((offset // 32).to_bytes(4, "little")).digest()
    gear = cdc.load_gear(ROOT)
    pieces = [data[i:i+n] for i, n in cdc.chunk(data, *cdc.PRESETS[0], gear)[7:71]]
    raw = [len(item) for item in pieces]
    sequence = pieces[:32] + pieces[13:21]
    logical = b"".join(sequence)
    require([n for _, n in cdc.chunk(logical, *cdc.PRESETS[0], gear)] == list(map(len, sequence)), "CSM cuts")
    return raw, logical[37:-73]


def shape(name, raw, stored):
    mixed = name in ("mixed", "prefer")
    copies = mixed or name in ("primary", "cover")
    keys = [i for i in range(32) if not mixed or i % 8 not in (3, 6)]
    payload = sum(stored[i] for i in keys)
    local = [i for i in keys if name == "local" or name == "prefer" and i % 8 < 2]
    remote = [i for i in keys if i not in local]
    if name == "merge":
        payload += sum(stored[32:56])
    if copies and name != "primary":
        starts = sum(i - 1 not in remote for i in remote)
        packs = 3 if local else 1
        ranges = starts + len(local)
        requests = starts
    else:
        packs = 8
        ranges = 8 if name == "merge" else 32
        requests = {"merge": 8, "batch": 8, "batch4": 8, "local": 0, "throttle": 8}.get(name, 32)
    return dict(seed=4 if mixed else 0, cache=4 if mixed else 0, candidates=(2 if copies else 1)*len(keys),
                selected=len(keys), payload=payload, verified=sum(raw[i] for i in keys),
                local_reads=len(local), local_bytes=sum(stored[i] for i in local),
                ranges=ranges, gets=requests, packs=packs)


def multipart_overhead(stored):
    # Fixed24 directory plus the per-frame hash table. Each pack alternates
    # a requested frame with a gap. MIME part order does not affect the size.
    overhead = 0
    for pack in range(8):
        offset = 64
        total = offset + sum(stored[pack::8]) + 8 * (24 + 36) + 104
        for index in range(pack, 32, 8):
            end = offset + stored[index] - 1
            header = f"--chunks\r\nContent-Range: bytes {offset}-{end}/{total}\r\n\r\n"
            overhead += len(header.encode("ascii")) + 2
            offset = end + 1 + stored[index + 32]
        overhead += len(b"--chunks--\r\n")
    return overhead


def audit(text):
    lines = iter(text.splitlines())
    marker, physical, lengths, digest = next(lines).split("\t")
    raw, expected = source()
    require(marker == "source" and list(map(int, physical.split(","))) == raw, "source geometry")
    require(digest == sha256(expected).hexdigest(), "expected digest")
    stored = list(map(int, lengths.split(",")))
    require(len(stored) == 64 and any(n < size for n, size in zip(stored, raw)), "encoding")
    for n, size in zip(stored, raw, strict=True):
        require(n > 0 and (n == size or 100*n <= 95*size), "stored extent")

    results, opens, lookup = [], {}, []
    for order in range(2):
        for extra in (False, True):
            for batch in (bool(order), not order):
                for phase in range(2):
                    row = next(lines).split("\t")
                    require(row[:5] == ["lookup", str(extra), str(bool(order)), str(batch), str(phase)], "lookup order")
                    count, opened, elapsed = map(int, row[5:])
                    require(count == (64 if extra else 32) and elapsed > 0, "lookup result")
                    if not phase:
                        require(opened > 0, "lookup did not open a segment")
                        opens.setdefault(extra, opened)
                    require(opened == (0 if phase else opens[extra]), "segment reuse")
                    lookup.append((extra, batch, phase, elapsed))

        for name in NAMES[::1 if order == 0 else -1]:
            for phase in range(2):
                row = next(lines).split("\t")
                require(row[:4] == ["restore", str(order), name, str(phase)] and row[-2] == digest, "restore order or digest")
                metrics = dict(zip(METRICS, map(int, row[4:-2]), strict=True))
                target = shape(name, raw, stored)
                retry = int(name == "throttle" and phase == 0)
                target["gets"] += retry
                extra = name in ("primary", "cover", "mixed", "prefer")
                target.update(bytes=len(expected), occurrences=40, keys=32, retries=retry,
                              opened=0 if phase else opens[extra], reorder=len(expected))
                for key, value in target.items():
                    require(metrics[key] == value, f"{name} {phase} {key} {metrics[key]} != {value}")
                crossed = target["payload"] - target["local_bytes"]
                grouped = name in ("batch", "batch4", "throttle")
                expected_entity = crossed + (multipart_overhead(stored) if grouped else 0)
                require(metrics["entity"] == expected_entity, "entity accounting")
                require(all(x >= 0 for x in metrics.values()) and 0 < metrics["first"] <= metrics["total"]
                        and metrics["allocated"] > 0, "time or footprint")
                trace = [] if not row[-1] else row[-1].split(",")
                require(len(trace) == metrics["gets"] and metrics["connections"] <= len(trace), "attempt count")
                outcomes = []
                limits = []
                for item in trace:
                    at, attempt, parts, concurrency, limit, outcome, duration = item.split(":")
                    slots = 4 if name.endswith("4") else 2
                    require(1 <= int(concurrency) <= slots and 1 <= int(limit) <= slots and
                            int(parts) == (4 if grouped else 1) and 0 < int(duration) <= int(at) <= metrics["total"],
                            "admission trace")
                    require(int(attempt) in (1, 2), "attempt")
                    outcomes.append(outcome)
                    limits.append(int(limit))
                require(outcomes.count("Throttle") == retry and outcomes.count("Success") == len(trace)-retry,
                        "unexpected outcome")
                require(sum(int(t.split(":")[1])-1 for t in trace) == retry and
                        (not retry or 1 in limits), "retry or reduction")
                results.append(dict(name=name, order=order, phase=phase, **metrics))
    require(next(lines, None) is None, "trailing record")
    return results, lookup


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: audit_plan.py raw.tsv")
    rows, lookups = audit(Path(sys.argv[1]).read_text(encoding="utf-8"))
    print(f"verified {len(rows)} restores and {len(lookups)} lookup controls")
