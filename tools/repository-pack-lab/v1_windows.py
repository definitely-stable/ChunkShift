"""Cross-check valid, multi-block Zstandard frames with more output than window."""

import argparse
from compression import zstd
import hashlib
import io
import itertools
import json
from pathlib import Path
import random

from v1_differential import compare
from v1_pack_verifier import export
from v1_vectors import encode


LEVELS = (1, 3, 7, 10, 19)
LOGS = (10, 11, 12, 14, 16, 17, 18, 19, 20)


def corpus(seed: int, window: int, variant: int) -> bytes:
    rng = random.Random(seed)
    length = window + rng.randrange(4096, 180224)
    if variant == 0:
        pattern = rng.randbytes(1024)
    elif variant == 1:
        pattern = rng.randbytes(321) + b"X" * 512 + rng.randbytes(132)
    elif variant == 2:
        # Exercise the inclusive distance limit with level 7.
        return rng.randbytes(window) * 2
    elif variant == 3:
        pattern = b"".join(f"doc {i}: token {rng.randrange(512):04}\n".encode() for i in range(2500))
    elif variant == 4:
        pattern = bytes(rng.randrange(8) for _ in range(65033))
    elif variant == 5:
        pattern = b"".join(rng.randbytes(rng.randrange(4, 20)) + b"hello world" * rng.randrange(1, 11)
                           for _ in range(1500))
    else:
        pattern = rng.randbytes(25411) + bytes(131071)
    return (pattern * (length // len(pattern) + 1))[:length]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dll", type=Path)
    args = parser.parse_args()
    command = ["dotnet", str(args.dll.resolve(strict=True)), "v1-verify-lines"]
    param = zstd.CompressionParameter
    digest = hashlib.sha256()
    total = 0
    for level, log in itertools.product(LEVELS, LOGS):
        batch = []
        for variant in range(7):
            name = f"level-{level}-log-{log}-variant-{variant}"
            raw = corpus(144 + total, 1 << log, variant)
            stored = zstd.compress(raw, options={param.compression_level: level, param.window_log: log,
                                                 param.checksum_flag: total % 2})
            if stored[4] & 32 or stored[5] != (log - 10) << 3:
                raise ValueError(f"{name}: encoder selected a different window")
            fixture = encode(name, 2, hashlib.sha256(name.encode()).digest(), [(raw, stored)])
            image = bytes.fromhex(fixture["packHex"])
            output = io.BytesIO()
            observed = export(io.BytesIO(image), output)
            if output.getvalue() != raw:
                raise ValueError(f"{name}: logical bytes changed")
            digest.update(len(image).to_bytes(8, "little"))
            digest.update(image)
            batch.append((name, image, observed.report()))
            total += 1
        compare(command, batch)
    print(json.dumps(dict(seed=144, levels=LEVELS, windowLogs=LOGS, zstd=zstd.zstd_version_info,
                          cases=total, corpusSha256=digest.hexdigest())))


if __name__ == "__main__":
    main()
