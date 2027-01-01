"""Summarize the short rebuild diagnostic. Optional argument points to the exact fixture directories."""
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
from statistics import median
from struct import iter_unpack, pack, unpack_from
import sys


def expected(folder):
    # Recreate the probe's output fingerprint from the Fixed24 tables.
    # This compares ordered rows, not an independent full validity verdict.
    digest = sha256()
    packs = sorted((p.read_bytes() for p in folder.glob("*.pack")), key=lambda b: b[16:48])
    for image in packs:
        suite, = unpack_from("<H", image, 12)
        n, = unpack_from("<I", image, len(image) - 96)
        digest.update(image[16:48] + sha256(image).digest() + pack("<3Q", suite, len(image), n))
    for image in packs:
        suite, = unpack_from("<H", image, 12)
        n, = unpack_from("<I", image, len(image) - 96)
        index = len(image) - 104 - 36 * n
        keys = {i: k for k, i in iter_unpack("<32sI", image[index:-104])}
        directory = image[index - 24 * n:index]
        for i, (offset, raw, stored, crc, code, _) in enumerate(iter_unpack("<QIIIHH", directory)):
            digest.update(image[16:48] + keys[i] + pack("<7Q", suite, i, offset, raw, stored, crc, code))
    return digest.hexdigest()


rows = defaultdict(dict)
maps = defaultdict(set)
for line in Path('results.tsv').read_text().splitlines():
    block, utc, engine, case, run, ticks, freq, cpu, alloc, count, checksum = line.split()
    assert int(count) == (65537 if case.startswith('dense') else 17)
    key = int(block), int(run)
    cell = rows[case, engine]
    assert key not in cell
    cell[key] = (int(ticks) * 1000 / int(freq), int(cpu) / 10000, int(alloc))
    maps[case].add(checksum)
assert len(rows) == 8 and len(maps) == 5
for case, witness in sorted(maps.items()):
    assert len(witness) == 1
    if len(sys.argv) > 1 and not case.endswith('-p0'):
        assert witness == {expected(Path(sys.argv[1]) / case)}, case
    for engine in ('base', 'new') if not case.endswith('-p0') else ('base',):
        cell = rows[case, engine]
        assert sorted(cell) == [(b, i) for b in (1, 2) for i in (0, 1, 2)]
        wall, cpu, alloc = zip(*(cell[k] for k in sorted(cell) if k[1]))
        print(case, engine, f"{median(wall):.2f} [{min(wall):.2f}, {max(wall):.2f}] ms",
              f"CPU {median(cpu):.2f} ms, {median(alloc)/2**20:.2f} MiB")
        if engine == 'new':
            pairs = [rows[case, 'base'][k][0] / cell[k][0] for k in sorted(cell) if k[1]]
            print('  paired old/new', [round(r, 3) for r in pairs])
