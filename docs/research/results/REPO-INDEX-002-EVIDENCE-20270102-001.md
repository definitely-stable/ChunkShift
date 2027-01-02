# Direct A at 100M keys on memory-backed files

**REPO-INDEX-002/EVIDENCE-20270102-001** · Refs #145, #11 and [#685](https://github.com/definitely-stable/ChunkShift/pull/685)

**ADOPT the existing 1 MiB option for this sparse, memory-backed workload.**
Keep the writer default. Opening more files can dominate when each access
has a fixed cost. **DEFER** a general size change. Both layouts contain
complete direct A segments. Neither uses an E2 directory or changes Fixed24.

## Question and rule

Can independently authenticated small segments reduce the first
`BatchLocate` cost even when both sets of files already live in RAM?
The [protocol](data/REPO-INDEX-002-20270102-001/README.md) required at least
2× fewer GIX bytes and at least 2× less elapsed time **in every pair**.
The [driver](data/REPO-INDEX-002-20270102-001/check.py) pins one workload
per width and alternates the order. The original seed-145 sorted distribution
is extended to 64 keys. Exactly one quarter miss. Verify the complete
descriptor and frame witness and the predicted I/O before accepting a row.

Both layouts refer to the same 100M generated keys. Use the
[original 200 images](REPO-INDEX-006-EVIDENCE-20261231-001.md) and their
[6,000-image refinement](REPO-INDEX-002-EVIDENCE-20261231-001.md).
Staging is outside the timers. The two inventories took 12,405,530,592 bytes
of tmpfs file contents together, independent of process RSS. Their original
creation cost, publication and eventual cleanup are outside this comparison.

## Runs

All three ran at [b0650bb](https://github.com/definitely-stable/ChunkShift/commit/b0650bb0a6442ec3ee7d8c1135a4a720939c9ffc)
with a clean checkout and the external driver above. The raw records
include separate source and driver hashes, all managed binary pins and
UTC timestamps. No scheduled observation was dropped or replaced.

* [REPO-INDEX-002/RUN-20270102-011-b0650bb-linux-x64](data/REPO-INDEX-002-20270102-001/r1/preflight.json)
  authenticated both catalogs, their parent relationship, the range
  geometry and all 6,200 GIX lengths, digests and footers.
* [REPO-INDEX-002/RUN-20270102-012-b0650bb-linux-x64](data/REPO-INDEX-002-20270102-001/r1/64.json)
  returned the same 48 exact hits and 16 misses in four fresh processes.
* [REPO-INDEX-002/RUN-20270102-013-b0650bb-linux-x64](data/REPO-INDEX-002-20270102-001/r1/1000.json)
  returned the same 750 exact hits and 250 misses in four fresh processes.

Linux x64, AMD EPYC 9V74, CPUs 3 and 4, four-CPU cgroup quota, 32 GiB
memory limit. SDK 11.0.101, .NET 10.0.16 Release JIT with tiering disabled,
CPython 3.14.10. The GC heap limit was 768 MiB. The RSS limit was 1 GiB
per worker. The active image budget was 64 MiB. Both layouts stayed below
the 72 B/key storage envelope. The first call used code warmed on two
unrelated images. All measured segments were fully read and verified.

## Results in launch order

Times and managed allocations add catalog open and view construction to
the first batch. Cost includes emitting answers and excludes preparation
of the keys, result array and final witness. Peak RSS covers the process.
All rows had zero additional major faults inside the measured interval.

| Keys | Target | GIX opens | GIX bytes | Wall ms | CPU ms | Allocated B | RSS MiB | Minor faults |
|---:|---|---:|---:|---:|---:|---:|---:|---:|
| 64 | Original | 56 | 1,736,537,376 | 2,912.45 | 2,911.05 | 31,145,608 | 81.54 | 7,610 |
| 64 | 1 MiB | 64 | 66,664,540 | 133.62 | 133.78 | 3,258,112 | 55.02 | 780 |
| 64 | 1 MiB | 64 | 66,664,540 | 100.77 | 100.32 | 3,258,112 | 54.83 | 780 |
| 64 | Original | 56 | 1,736,537,376 | 4,385.04 | 4,361.09 | 31,145,608 | 81.50 | 7,610 |
| 1,000 | 1 MiB | 920 | 958,467,632 | 2,747.75 | 2,739.38 | 4,045,632 | 55.81 | 1,022 |
| 1,000 | Original | 199 | 6,170,909,604 | 14,333.12 | 14,217.91 | 31,277,168 | 81.94 | 7,692 |
| 1,000 | Original | 199 | 6,170,909,604 | 11,533.35 | 11,471.36 | 31,277,168 | 81.57 | 7,692 |
| 1,000 | 1 MiB | 920 | 958,467,632 | 2,324.15 | 2,314.35 | 4,045,632 | 55.85 | 1,022 |

At 64 keys the original read 26.05 times as many image bytes and took
21.80 and 43.52 times as long. At 1,000 keys those ratios were 6.44 for
bytes and 5.22 and 4.96 for elapsed time. All four pairs met the rule.
The catalog grew from 22,496 to 672,096 bytes. Extra opens were 8 and
721 per batch, respectively. Total storage including the catalog grew
from 6,201,941,696 to 6,203,588,896 bytes. The two observations per cell
cannot establish a latency distribution or a stable speed ratio.

The temporary files were removed after the audit. The original experiment
pins and input materials are retained separately. This diagnostic says
nothing about dense requests, device-cold NVMe, real pack payloads, mmap,
network round trips, repeated sessions, compaction cost or publication
durability. The separate [update comparison](REPO-INDEX-002-EVIDENCE-20261231-007.md)
shows why read-only evidence cannot set a universal policy.

## Recheck

Follow the [launch instructions](data/REPO-INDEX-002-20270102-001/README.md)
using the driver from this record outside a clean measured checkout.
The `audit` command needs the stored JSON, the recorded script and source
files at `b0650bb`. It reconstructs the query keys, all answers and
predicted open counts. It does not need the temporary GIX files or .NET.

For a portable [independent review](data/REPO-INDEX-002-20270102-001/review.md)
run the [standalone checker](data/REPO-INDEX-002-20270102-001/verify.py) in a
checkout of this record.

```sh
python3 -I -S -B docs/research/results/data/REPO-INDEX-002-20270102-001/verify.py --self-test
```

It verifies the two GICs and recomputes physical answer witnesses, image
counts and the rule without importing the acquisition code. It checks
the stored preflight record. The original image bytes are outside that replay.
The 64 queries form a subset of the larger batch. At 1,000 queries, three
original images and 210 split images were opened solely to answer misses.
Those reads increased from 93,028,788 to 219,749,324 bytes. Total image
traffic still fell. More miss-heavy or differently clustered keys may
change the result.
