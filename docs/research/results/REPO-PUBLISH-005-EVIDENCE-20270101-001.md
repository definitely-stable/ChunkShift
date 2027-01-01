# REPO-PUBLISH-005 · One million distinct keys through five generations

**REPO-PUBLISH-005/EVIDENCE-20270101-001** · Refs #11 and #145 · 2027-01-01.

**ADOPT** this bounded correctness probe for direct A and Fixed24.
**DEFER** larger physical scale and performance conclusions. The largest
completed repository here has 1,000,000 distinct keys and 1,000,001
physical locations. No complete 10M, 100M or 1B physical repository was
created in this study.

[Protocol and reproduction](../../../tools/repository-pack-lab/V1-PHYSICAL.md) ·
[Worker](../../../tools/repository-pack-lab/V1PhysicalRepository.cs) ·
[Independent 1M replay](data/REPO-PUBLISH-005-20270101-001/replay.py) ·
[Raw phases, timings, pins, controls and sizes](data/REPO-PUBLISH-005-20270101-001/results.json)

## Question and rule

Can a real repository with one million distinct four-byte objects preserve
every address and logical byte through a competing append, compaction and
loss of the entire derived index? Require a single rebase, old-reader
isolation, unchanged logical membership after both maintenance operations,
the complete ordered location witness before and after rebuild, exact
source bytes, all expected query results and measured resource limits.
Require the independent decoder to agree on the final catalog and retained
physical projection. Reject a mismatch or incomplete attempt. No timing
threshold, cross-backend winner or release decision is attached.

## Measurements

Run IDs use `REPO-PUBLISH-005/RUN-20270101-NNN-e7418cd-linux-x64`. A new
process and directory were used for each row on a shared Linux x64 host,
one logical CPU per worker, Release .NET 10.0.16 JIT. Each row is a
single observation. CPU time is the sum of phase process counters.
Retained bytes count all fixture files, including historical generations
and the losing publication. Independent replay is outside these timings.

| NNN | Distinct | Capacity | Packs | CRC32C | Wall s | CPU s | Peak MiB | Retained B |
|---|---:|---:|---:|---|---:|---:|---:|---:|
| 001 | 4,096 | 1,024 | 5 | portable | 3.30 | 1.98 | 59.54 | 1,032,278 |
| 002 | 100,000 | 4,096 | 26 | portable | 21.67 | 17.15 | 115.03 | 25,043,522 |
| 003 | 100,000 | 50,000 | 4 | portable | 32.48 | 22.60 | 114.49 | 25,012,722 |
| 004 | 100,000 | 50,000 | 4 | SSE4.2 | 10.91 | 10.07 | 106.92 | 25,012,722 |
| 005 | 1,000,000 | 50,000 | 22 | SSE4.2 | 139.09 | 80.47 | 514.95 | 250,037,922 |

All five workers passed. Rows 001–004 are developmental checks only.
Rows 001–003 predate event instrumentation and selectable CRC. The same
100k source and layout in 003 and 004 produced identical stage roots,
catalogs, ordered projection and logical SHA-256. Random index namespaces
give different generation IDs. Different worker builds and severe host
contention prevent attributing elapsed differences to CRC. Rows 001 and
002 also passed the existing independent generation check. No failed size
trial was excluded.

### Full 1M trial

| Phase | Wall s | CPU s |
|---|---:|---:|
| Produce real packs | 12.92 | 11.77 |
| First publication and open | 23.18 | 22.08 |
| Competing appends and rebase | 9.71 | 5.84 |
| Pinned reader samples | 2.15 | 1.24 |
| Compaction | 9.85 | 4.77 |
| Hash all compacted locations | 4.90 | 1.29 |
| Remove access, fail fresh open, rebuild, restore old namespace | 20.71 | 10.90 |
| Match every GIX address and the ordered witness | 15.40 | 6.19 |
| Decode every physical pack and compare logical bytes | 5.50 | 2.58 |
| Reopen old generations | 2.79 | 1.81 |
| Queries including setup and validation | 31.88 | 12.00 |

G1 held 997,952 locations. One additional 1,024-frame pack won the race
as G2. A second pack with 1,024 new frames and the alternate zero rebased
as G3. Its two deltas and four base segments occupied 62,006,870 bytes.
Compaction rewrote 62,007,278 bytes in five stable segments. Rebuilding
G5 from 64,003,760 physical bytes recovered the G4 membership and address
projection. The recovered GIC occupied 656 bytes. There were 89 PackTable
entries across five segments, 6,764 bytes with repetitions, for 22
distinct packs. The complete GIX cost was 62.0072 bytes per location.

The longest initial publication interval was 17.61 CPU seconds from
packs ready to first staged segment. This includes full pack verification,
run sorting, merge startup and the first GIX. The later rebuild reached
the first staged segment at 8.36 CPU seconds. These checkpoints cannot
apportion the time inside that interval or distinguish cache and JIT
effects. Preserve complete verification when investigating it further.

Five live runs reached the expected 92,000,092 bytes. The largest staged
GIX was 15,501,768 bytes and the combined observed peak was 107,501,860
bytes. No fixture temporary files or run files remained. Total process
managed allocations across phases were 1,838,232,136 bytes. The active
G5 image bound was 15,501,768 bytes. OS peak working set covered all
live views, sort and verification buffers, runtime and query arrays.

Batch sizes of 1,000, 10,000 and 1,000,000 returned 943, 9,413 and
941,178 locations respectively, opening 4, 4 and 5 segments. The first
zero point lookup opened one segment. Its repeat required no new image.
Each packet of probes contains both expected hits and misses. These
observations cannot establish cold latency or production throughput.

Independent CPython 3.14.10 followed the G5 pin and checked the pack
descriptors, every byte and all 1,000,001 indexed locations in both
directions. The caller set the exact aggregate budget to include the
one extra location. Per-pack and per-segment limits were unchanged.
Replay took 240.51 s wall, 79.84 s CPU and 390.98 MiB peak RSS. The
4,000,000-byte logical stream produced SHA-256
`02e21fa3c89fa7d7b61826918a8bd35d3127827b4ef3f3ee47ade5e64e3c2a80`.
Six worker admission controls and seven replay mutation controls were
rejected. The evidence records the exact checks. This checks generated
four-byte payloads and physical placement. It does not cover CDC,
compression, manifests, live remote storage or user-file throughput.

## Size calculations only

The following `repo-physical plan` results assume a capacity of 50,000
frames. The physical and allocation formulas appear in the protocol.
Filesystem overhead and working space outside this worker are additional.

| Distinct | Packs | Pack B | One GIX set upper B | Repository allowance B | Sort scratch B |
|---|---:|---:|---:|---:|---:|
| 10M | 202 | 640,034,000 | 620,324,470 | 2,568,116,274 | 920,000,092 |
| 100M | 2,002 | 6,400,336,400 | 6,230,601,910 | 25,159,250,994 | 9,200,000,092 |

The [prior repeated-lookup study](REPO-PUBLISH-004-EVIDENCE-20270101-001.md)
and [billion-key generated-index study](REPO-INDEX-007-EVIDENCE-20270101-001.md)
answer separate questions. The latter measured 62,019,192,000 bytes of
synthetic GIX and a 224,096-byte catalog with 250,000 PackTable entries.
A billion real four-byte bodies alone would require at least 64 billion
pack bytes plus per-pack overhead under this Raw layout, before indexes
and history. No physical billion-key experiment was run. Future work
should isolate first-publication CPU cost and admit larger physical
trials only with explicit time, disk, scratch and memory budgets.
