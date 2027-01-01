"""Independent exact ordinal coverage for the fixed 2,097,153-address G1.

The C# pack reader already verified the physical pack checksums and index.
Here pack bytes are pinned by the retained digest. Compare every Fixed24
directory row and SHA-256 payload preimage to the corresponding GIX columns.
Predict the sort population from position arrays in ordinal order.
"""
from array import array
from hashlib import sha256
import json
from pathlib import Path
import struct
import sys

from measure import MAPS, require

N = 2_097_153
CAP = 50_000
COUNT = 42


def load(path, length):
    require(path.stat().st_size == length)
    with path.open("rb") as stream:
        raw = stream.read(length + 1)
    require(len(raw) == length)
    return raw


def check(path, magic, size, pin=None):
    raw = load(path, size)
    require(raw[:8] == magic and raw[8:10] == b"\x01\x00")
    require(sha256(memoryview(raw)[:-32]).digest() == raw[-32:])
    require(pin is None or pin == raw[-32:])
    return raw


def packs(fixture, root):
    known = {}
    raw_hash = sha256()
    for i in range(COUNT):
        first = i * CAP
        count = min(CAP, N - first)
        pack = sha256(f"scale-v1/physical-{N + 2048}-{CAP}/{i}".encode()).digest()
        data = load(fixture / (pack.hex() + ".pack"), 168 + 64 * count)
        require(data[:8] == b"CSHPACK1" and data[16:48] == pack)
        bodies = data[64:64 + 4 * count]
        require(bodies == struct.pack(f"<{count}I", *range(first, first + count)))
        raw_hash.update(bodies)
        checksums = array("I")
        records = memoryview(data)[64 + 4 * count:64 + 28 * count]
        for j, (off, raw, stored, crc, flags) in enumerate(struct.iter_unpack("<QIIII", records)):
            require(off == 64 + 4 * j and raw == stored == 4 and flags == 0)
            checksums.append(crc)
        descriptor = pack + sha256(data).digest() + struct.pack("<QI", len(data), count)
        known[pack] = (descriptor, first, checksums, array("I", [0]) * count)
    expected_root = b"".join(struct.pack("<I", 2) + known[key][0] for key in sorted(known))
    require(root[12:64] == struct.pack("<II", 0, COUNT) + bytes(44) and root[64:-32] == expected_root)
    return known, raw_hash.hexdigest()


def inspect(parent):
    fixture = parent / "fixture" / "physical"
    prep = json.loads((parent / "prep" / "6.json").read_bytes())["phases"][-1]
    ref = check(fixture / "ref-main.head", b"CSREF001", 128)
    require(ref[10:32] == struct.pack("<HIQQ", 96, 0, 1, 0) and ref[32:64] == sha256(b"main").digest())
    generation = ref[64:96]
    g = check(fixture / (generation.hex() + ".gen"), b"CSREPG01", 192, generation)
    require(g[10:64] == struct.pack("<HIQQ", 160, 0, 1, 0) + bytes(32))
    root_id, catalog_id, space = g[64:96], g[96:128], g[128:160]
    require([generation.hex(), root_id.hex(), catalog_id.hex()] ==
            [prep[key] for key in ("generation", "root", "catalog")])
    root = check(fixture / (root_id.hex() + ".root"), b"CSROOT01", 96 + 80 * COUNT, root_id)
    known, output_sha = packs(fixture, root)
    index = fixture / ("idx-" + space.hex())
    catalog = check(index / (catalog_id.hex() + ".gic"), b"CSIGEN01", 96 + 5 * 112, catalog_id)
    require(catalog[10:64] == struct.pack("<HII", 64, 0, 5) + bytes(44))
    total = images = 0
    before = b""
    order = {}
    for entry in range(5):
        slot = catalog[64 + entry * 112:64 + (entry + 1) * 112]
        rows = min(500_000, N - total)
        require(slot[:16] == struct.pack("<HHIII", 1, 2, rows, 0, COUNT))
        pin = slot[80:112]
        blob = check(index / (pin.hex() + ".gix"), b"CSGIDX01", 96 + 62 * rows + 76 * COUNT, pin)
        images += len(blob)
        require(blob[10:64] == struct.pack("<HHHIII", 64, 2, 0, rows, 0, COUNT) + bytes(36))
        require(slot[16:48] == blob[64:96] and slot[48:80] == blob[32 + 32 * rows:64 + 32 * rows])
        ids = sorted(known)
        require(blob[64 + 62 * rows:-32] == b"".join(known[pack][0] for pack in ids))
        table = [(pack, *known[pack][1:]) for pack in ids]
        # All columns are little endian on the recorded host. Keep ownership
        # of just one segment, all frame CRCs and the ordinal positions.
        require(sys.byteorder == "little")
        view = memoryview(blob)[64:]
        columns = [view[start * rows:end * rows].cast(fmt)
                   for start, end, fmt in ((32, 36, "I"), (36, 40, "I"), (40, 48, "Q"),
                                           (48, 52, "I"), (52, 56, "I"), (56, 60, "I"), (60, 62, "H"))]
        for row, (idx, ordinal, offset, raw, stored, crc, encoding) in enumerate(zip(*columns, strict=True)):
            pack, first, checksums, positions = table[idx]
            require(positions[ordinal] == 0 and offset == 64 + 4 * ordinal and raw == stored == 4)
            require(checksums[ordinal] == crc and encoding == 0)
            key = blob[64 + 32 * row:96 + 32 * row]
            require(key > before and sha256(struct.pack("<I", first + ordinal)).digest() == key)
            before = key
            total += 1
            positions[ordinal] = total
            order.setdefault(pack, ordinal)
        del view, columns, blob
    require(total == N and images == prep["detail"]["indexBytes"] and len(order) == COUNT)
    lanes = {}
    for lane, budget in MAPS.items():
        remaining = budget // 8
        deferred = []
        pending = 0
        for pack, first_ordinal in order.items():
            pos = known[pack][3]
            require(first_ordinal > 0 and 0 not in pos)
            if len(pos) <= remaining:
                remaining -= len(pos)
            else:
                deferred.append(pack.hex())
                # The longest increasing prefix of positions in ordinal order
                # covers all rows which can be accepted immediately.
                start = next((i for i in range(1, len(pos)) if pos[i] < pos[i - 1]), len(pos))
                pending += len(pos) - start
        runs = 0 if pending <= 500_000 else (pending + 499_999) // 500_000
        lanes[lane] = dict(mapBytes=budget, remaining=remaining, deferredPacks=deferred,
                           pending=pending, runs=runs, spillBytes=pending * 92 if runs else 0)
    return dict(locations=total, imageBytes=images, logicalSha256=output_sha, generation=generation.hex(),
                root=root_id.hex(), catalog=catalog_id.hex(), lanes=lanes)


if __name__ == "__main__":
    print(json.dumps(inspect(Path(sys.argv[1])), indent=2))
