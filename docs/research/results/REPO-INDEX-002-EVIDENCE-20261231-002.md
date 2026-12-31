# REPO-INDEX-002/EVIDENCE-20261231-002 · Dense reads and verified E2 sections

Refs #145, [PR #643](https://github.com/definitely-stable/ChunkShift/pull/643).

**ADOPT** bounded ordinal histograms, one operation-local permutation
workspace, single-layer grouping and exact charging of fitting generations
in the private direct A reader. **DEFER** E2 as a persisted format and
any universal section target. Keep the existing whole-file backend,
writer defaults, full-key verification and optional image cache.
No change to Fixed24, GIX, GIC, identities or public APIs.

## Decision and controls

The [earlier paired replays](REPO-INDEX-002-EVIDENCE-20261231-001.md)
reduced allocations but showed a repeatable regression for 1,000 sorted
queries on the real 1 MiB layout. This run compared both previous DLLs
again with the same new lab. Use the controls measured here when comparing
time. Host noise was substantial even with CPU affinity.

* [Protocol and decision rules](../../../tools/repository-pack-lab/V1-SECTIONS.md)
  committed before the retained run. **REPO-INDEX-002/RUN-20261231-004-5900a1e-linux-x64**
  at `5900a1e73fe59ce84f21960648758c27409d6389`.
  [Raw counters, order and pins](data/REPO-INDEX-002-20261231-004/results.json),
  SHA-256 `f7a39c3e4252928cd63e7cbb2f690623b68a7e74cb574f045158bb10eab56717`.
* Exact length uses `ea545be` (001), guarded capacity `9d8c810` (003).
  The latter has the same Repository source as the pre-change PR head
  `cca31e9`. Each worker reports its loaded Repository assembly digest.
  All four modes run the same PackLab. For direct and E2 even the
  Repository assembly is identical.
* Linux x64, AMD EPYC 9V74, affinity CPU 2, four-CPU quota and 32 GiB
  cgroup limit. Release .NET 10.0.8, SDK 10.0.204, tiering disabled,
  Python 3.14.10. One process and fresh application view per worker.
  Code warm-up used unrelated images. The OS page cache was uncontrolled.
  Split files use the existing sequential hint and E2 a random-access
  handle. Results include those choices. There was no remote device test.
* 78 workers, 90 calls, four balanced orders per primary cell. Report
  medians of **per-call sums** of open and checked batch, including
  emission. Preallocated output, post-call witness, staging and full
  admission are outside these times. Allocation is cumulative within
  those two timed regions. Peak RSS includes the process exit observation.

## One million real pack locations, 1 MiB goal

All 1,024 pack descriptors recur in each of 64 files. Both dense batches
touch all 66,986,880 GIX bytes. Eight queries touch seven images and
7,309,950 bytes. Every fourth key is absent. Minor faults cover the first
open and batch. There were zero major faults across the measured intervals.

| Queries | Reader | Elapsed ms | CPU ms | Allocated MiB | Minor faults | Max RSS MiB |
|---:|---|---:|---:|---:|---:|---:|
| 1,000 | Exact | 181.07 | 181.06 | 15.60 | 3,099 | 45.38 |
| 1,000 | Guarded | 167.69 | 167.50 | 8.71 | 2,286 | 45.29 |
| 1,000 | **Direct A** | **142.35** | **142.35** | **1.21** | **356** | 37.30 |
| 1,000 | E2 | 150.67 | 150.65 | 1.17 | 347 | 37.30 |
| 10,000 | Exact | 198.50 | 198.49 | 15.60 | 3,435 | 45.21 |
| 10,000 | Guarded | 196.33 | 196.32 | 8.71 | 2,656 | 47.30 |
| 10,000 | Direct A | 131.47 | 131.46 | 1.21 | 775 | 39.55 |
| 10,000 | E2 | 150.27 | 150.23 | 1.17 | 767 | 39.62 |
| 8 | Exact | 19.47 | 19.48 | 3.83 | 988 | 40.12 |
| 8 | Guarded | 18.89 | 18.89 | 1.86 | 484 | 38.16 |
| 8 | Direct A | 14.24 | 14.25 | 1.16 | 304 | 37.04 |
| 8 | E2 | 11.35 | 11.36 | 1.15 | 303 | 37.13 |

Direct A met all four predeclared checks. At 1,000 queries elapsed fell
15.1% versus guarded and 21.4% versus exact. CPU fell 15.0% and 21.4%.
Allocation fell from 9,134,928 to 1,264,768 B versus guarded (86.2%).
Eight-query CPU fell 24.6%. At 10,000 queries the elapsed reduction versus
guarded was 33.0%. The primary E2 median was 5.8% higher than A. It missed
the 10% saving screen, although eight-query E2 beat A by 20.3%.

| Primary elapsed (ms) | Round 1 | Round 2 | Round 3 | Round 4 |
|---|---:|---:|---:|---:|
| Exact | 214.25 | 185.23 | 131.41 | 176.90 |
| Guarded | 136.75 | 115.38 | 198.63 | 303.93 |
| Direct A | 112.27 | 175.56 | 118.51 | 166.19 |
| E2 | 318.80 | 114.74 | 176.99 | 124.34 |

The guarded median itself beat exact in this run, reversing the earlier
ordering. A beat guarded in three of four rounds and exact in all four.
Only two of four rounds favored A over E2. The timings cannot establish
a general E2 penalty, a per-feature speedup or a tail percentile. The
10,000-query median below the 1,000-query median also illustrates noise.
Both cover the same bytes. Allocation and read counts are more stable.

## Same directory boundaries inside one E2 file

Section sizes are goals. A stores a GIC and independent GIX files.
E2 stores exactly those bytes in one bounded object plus 64 header bytes.
The directory stays pinned for the lifetime of the view. First-use totals
below include all directory bytes. Add exactly 64 B to either A transfer
column for E2. For the dense batch the first read fetches the whole index.

| MiB | Slots | A / E2 directory B | A point B | A 1k B | A / E2 point ms | A / E2 1k ms |
|---:|---:|---:|---:|---:|---:|---:|
| 1 | 64 | 7,264 / 7,328 | 1,055,794 | 66,994,144 | 10.04 / 4.91 | 142.35 / 150.67 |
| 2 | 32 | 3,680 / 3,744 | 2,100,816 | 64,497,120 | 12.91 / 6.42 | 136.77 / 118.50 |
| 4 | 16 | 1,888 / 1,952 | 4,196,174 | 63,248,608 | 18.46 / 14.74 | 132.64 / 157.47 |
| 8 | 8 | 992 / 1,056 | 7,268,246 | 62,624,352 | 18.88 / 23.44 | 179.80 / 198.74 |
| 16 | 4 | 544 / 608 | 15,578,464 | 62,312,224 | 54.44 / 74.67 | 286.91 / 311.55 |

Each point uses one image. A opens two files and E2 one. The unmerged
remote proxy is two objects versus three logical ranges (header, GIC,
image). For 1k the table gives the same model with every image selected.
The A column also counts local opens. E2 opens one local file regardless
of range count. These figures model independent authenticated units,
while system calls depend on the stream implementation. A transport could
merge contiguous E2 ranges. No transport or range coalescer was measured here.

| MiB | 1k A / E2 fetches | A / E2 minor faults point | A / E2 minor faults 1k | Warm hits each | A / E2 repeat ms |
|---:|---:|---:|---:|---:|---:|
| 1 | 65 / 66 | 302 / 303 | 356 / 347 | 64/64 | 4.04 / 4.41 |
| 2 | 33 / 34 | 588 / 589 | 635 / 632 | 32/32 | 5.11 / 2.91 |
| 4 | 17 / 18 | 1,254 / 1,252 | 1,321 / 1,324 | 16/16 | 2.98 / 4.83 |
| 8 | 9 / 10 | 2,097 / 2,099 | 2,478 / 2,480 | 8/8 | 18.66 / 3.42 |
| 16 | 5 / 6 | 4,388 / 4,390 | 4,433 / 4,434 | 4/4 | 4.40 / 3.43 |

The 1 MiB dense first-read row reports the median of four calls per mode.
Each other sweep cell and each cache replay has a single observation.
The 18.66 ms sample is retained. The repeat uses a separate worker with
spares enabled for both calls. Initial image hits were zero. Identical
repeats in both modes had 100% image hits, zero reads and zero additional
metadata bytes. Eight-key repeats also reused 7/7. The largest fitting
set held 66,986,880 image bytes. Peak RSS across all query workers was
100.80 MiB and across staging workers 114.23 MiB.

A fixed reserve for the largest active image could evict a larger
predecessor when the final range was short. A 296 + 234 B test first
observed three opens across two calls with a 530 B budget. It now sees
two. With 529 B it still sees four. Exact-sized active and spare images
are disjoint. When the entire pinned generation fits, charging each slot
once suffices. Over-budget views retain the prior per-layer reserve and
eviction policy. Spare caching remains opt-in.

## Integrity, costs and next decision

* One operation-owned array serves all layers and is released on exit.
  The two histograms fit at most 8,192 counters. Larger or sparse domains
  use byte radix. Ordered input skips the permutation. Bounds and
  validation order are in the [candidate contract](../../architecture/GLOBAL-INDEX-V1-CANDIDATE.md).
  The new grouped path applies to one layer only. Overlapping levels retain
  their merge, priority, conflict checks and all physical representations.
* All 90 calls matched independently reconstructed answer digests including
  misses, positions, every descriptor and frame field. The reader still
  checks the complete selected GIX against the pinned GIC and validates
  internal structure before emitting any match from that image. A miss
  inside a damaged section fails. Full admission additionally rejects a
  catalog omitting a sibling needed for complete pack coverage.
* Every one of the five E2 layouts passed full C# admission on 1,000,000
  locations and 1,024 packs. Python checked all bytes against the original
  independently verified pins. For the two smaller profiles it also parsed
  every physical row, including alternate encodings, across 64,000 SHA-256
  and 4,000 BLAKE3 locations. Counts across layouts refer to the same data.
  At 1 MiB, E2 creation took 492 ms and full admission 4,007 ms with
  91,831,640 B of spill. Neither step changed an index head.
* E2 adds an envelope pin, size and topology rules, a bounded range
  stream, an offset array and handle lifetime management. It retains
  all 65,536 pack rows at 1 MiB. There is no dictionary saving here.
  The next useful comparison is a transport with a specified request
  cost and bounded merging of adjacent ranges while retaining each
  section's digest and full checks. Use both scattered and adjacent
  accesses before considering a shared dictionary or any format freeze.
  These short local runs leave #145 open.

## Offline verification

```sh
lab=tools/repository-pack-lab
run=docs/research/results/data/REPO-INDEX-002-20261231-004
python3.14 -B "$lab/v1_sections.py" "$run" --audit
python3.14 -B -m unittest discover -s "$lab" -p 'test_v1_section*.py'
```
