"""Reproduce synthetic child catalog pins from the original authenticated images alone."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import struct

from v1_first import GOALS, MIB, PART, audit, catalog, original, synthetic
from v1_scale import require
from v1_segment_oracle import _authenticate, _read


def ordinals(start, count):
    """Expand consecutive runs of up to 4,000 frames per pack."""
    first = start // 4000
    stop = start + count
    for p in range(first, (stop + 3999) // 4000):
        length = min(stop, (p + 1) * 4000) - max(start, p * 4000)
        yield struct.pack("<I", p - first) * length


def slice_pin(image, start, part):
    # Derive a GIX independently from each old column and the known rank
    # distribution. The target files and their directory are never inputs.
    n = part.keys
    header = struct.pack("<8sHHH2xIII36x", b"CSGIDX01", 1, 64, 2, n, 0, part.packs)
    digest = sha256(header)
    digest.update(image[64 + 32 * start:64 + 32 * (start + n)])
    for run in ordinals(start, n):
        digest.update(run)
    base = 64 + 36 * PART
    for width in (4, 8, 4, 4, 4, 2):
        digest.update(image[base + start * width:base + (start + n) * width])
        base += PART * width
    table = base + 76 * (start // 4000)
    digest.update(image[table:table + 76 * part.packs])
    return digest.digest()


def check(data, images, profile):
    src = original(profile)
    _, parent, entries = catalog(images / "scale", src["catalog"])
    require(parent is None and len(entries) * PART == src["keys"], "Source geometry")
    outputs = {}
    for goal in GOALS[profile]:
        parts = synthetic(profile, goal)
        header = struct.pack("<8sHHH2xI12x32s", b"CSIGEN01", 1, 64, 1, len(parts), bytes.fromhex(src["catalog"]))
        outputs[goal] = sha256(header), iter(parts)
    expected_ordinals = b"".join(ordinals(0, PART))
    for entry in entries:
        require((entry.suite, entry.keys, entry.copies, entry.packs) == (2, PART, 0, PART // 4000),
                "Source distribution")
        path = images / "scale" / (entry.digest.hex() + ".gix")
        image = memoryview(_read(path, 64 * MIB, entry.size))
        _authenticate(image, entry.digest)
        require(image[64 + 32 * PART:64 + 36 * PART] == expected_ordinals, "Source pack mapping")
        for digest, parts in outputs.values():
            start = 0
            while start < PART:
                part = next(parts)
                require(start + part.keys <= PART, "Crossing slice")
                digest.update(struct.pack("<HHIII32s32s32s", 1, 2, part.keys, 0, part.packs, part.first, part.last,
                                          slice_pin(image, start, part)))
                start += part.keys
        del image
    for goal, (digest, parts) in outputs.items():
        pin = data["stages"][f"{profile}-{goal * MIB}"]["inventory"]["catalog"]
        require(next(parts, None) is None and digest.hexdigest() == pin, "Synthetic map mismatch")
        print(profile, goal, pin)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("images", type=Path)
    args = parser.parse_args()
    saved = json.loads((args.directory / "results.json").read_bytes())
    audit(saved)
    for name in ("1M", "10M", "100M"):
        check(saved, args.images, name)
