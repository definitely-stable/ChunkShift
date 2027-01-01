"""Private rehearsal arithmetic. Creates no physical packs and does no timing."""
import json
import math
from pathlib import Path


def plan(n):
    million = 1_000_000
    frames = 50_000
    base = n - 2048
    count = n + 1
    lengths = [min(frames, base - i) for i in range(0, base, frames)] + [1024, 1025]
    sizes = [168 + 64 * value for value in lengths]
    assert sum(lengths) == count
    packs = len(lengths)
    stable_runs = (count + 499_999) // 500_000
    segments = (count + 499_998) // 499_999
    row_bound = packs * segments
    image = 62 * count + 96 * segments + 76 * row_bound
    staged = 62 * 500_000 + 96 + 76 * packs
    scratch = 92 * count
    permanent = sum(sizes) + 3 * image + (64 << 20)
    assert stable_runs <= 256
    # Greedy whole-pack cohorts. Each resume hashes all earlier packs again.
    groups = []
    offset = 0
    while offset < packs:
        end = offset
        size = 0
        while end < packs and size + lengths[end] <= million:
            size += lengths[end]
            end += 1
        assert end > offset
        groups.append((size, sum(sizes[:offset])))
        offset = end
    repeated_hash = sum(previous for _, previous in groups) + 9 * sum(sizes)

    # Model CPU in seconds. Use the measured 1M uninterrupted pilot inputs, separate
    # the extra admission sort and the explicit predecessor rechecks.
    units = n / million
    sort = units * math.log2(count) / math.log2(million + 1)
    images = image / 62_007_278
    single = staged / 15_501_768
    query = (3 * image + staged) / 201_523_106
    rows = []

    def step(name, work, admissions, recheck, physical=None):
        resume = 2 + recheck / 100_000_000
        ordinary = work + resume + admissions * 10 * sort
        stress = work + resume + admissions * 20 * sort
        rows.append(dict(name=name, physicalFrames=physical, recheckBytes=recheck, admissions=admissions,
                         nominalCpu=ordinary, stressCpu=stress, proposedWall=max(30, math.ceil(3 * stress))))

    for number, (size, prior) in enumerate(groups, 1):
        step(f"prepare-{number}", (11.775 + 2.576) * size / million, 0, prior, size)
    for name, workload, admissions in [
        ("publish", 22.083 * sort, 1),
        ("append", (5.839 + 1.244) * images, 3),
        ("compact", 4.767 * images, 1),
        ("baseline", 1.286 * images, 0),
        ("recover", 10.904 * sort, 1),
        ("projection", 6.186 * images, 0),
        ("verify", 2.576 * units, 0),
        ("history", 1.809 * single, 0),
        ("queries", 12.000 * query, 0),
    ]:
        step(name, workload, admissions, sum(sizes))
    assert sum(r["recheckBytes"] for r in rows) == repeated_hash
    assert all(1 <= r["proposedWall"] <= 86400 for r in rows)
    return dict(distinct=n, physical=count, packs=packs, packBytes=sum(sizes), upperImageBytes=image,
                maxGixBytes=staged, recoveredGicBytes=96 + 112 * segments,
                maxCatalogBytes=96 + 112 * max(segments, math.ceil(base / 500_000) + 2),
                upperTableRows=row_bound, upperTableBytes=76 * row_bound,
                permanent=permanent, scratch=scratch, stagedPlusScratch=staged + scratch,
                runs=stable_runs, upperSegments=segments, maxCumulativeSortWrites=8 * scratch,
                maxRunReaderBlocks=512 * 92 * stable_runs, groups=len(groups), repeatedHashBytes=repeated_hash,
                execution=rows)


if __name__ == "__main__":
    for n in (10_000_000, 100_000_000):
        p = plan(n)
        rows = p.pop("execution")
        print(json.dumps(p))
        summary = lambda sample: [round(sum(r[k] for r in sample), 1)
                                  for k in ("nominalCpu", "stressCpu", "proposedWall")]
        print("prepare", summary(rows[:-9]), "max group", max(r["proposedWall"] for r in rows[:-9]))
        for line in rows[-9:]:
            print(line["name"], summary([line]))
        print("total", summary(rows))
