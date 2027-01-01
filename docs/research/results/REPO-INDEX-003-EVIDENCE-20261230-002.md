# REPO-INDEX-003 · Repeated lookup under a PackIndex byte limit

**REPO-INDEX-003/EVIDENCE-20261230-002** · Refs #145 E3 and #144 · RUNNING

**DEFER layout and cache policy selection. Keep direct A as the baseline.**
On one million entries, a repeated scan of 64 packs defeated a 1 MiB LRU
in ascending pack order. Serving resident groups first avoided 48 of 192
opens on repeats. The measured times do not establish a speed gain. With
4 MiB all 64 pack indexes fit. That reduced repeat opens to zero, while
the initial fill still incurred the full read cost.

## Decision and interpretation

The [protocol and decision rule](../../../tools/repository-pack-lab/V1-CACHE.md)
were committed before this run. The hypothesis about reuse held when all
touched indexes fit. Serving cached groups first met the rule for further
study by reducing both opens and logical metadata bytes on every undersized
wide case, across both suites. The initial query in each cell starts empty.

- **Repeated 8 packs, one million locations.** The active indexes used
  501,312 bytes. At 256 KiB ordinary LRU hit zero of 24 pack groups on
  the three repeats. Serving resident groups first hit 12. With 1 MiB
  both hit 24. When the window moved, both hit 20 of 24 at 1 MiB and
  opened four new packs. The union of the three windows used 751,840 bytes.
- **Repeated 64 packs, one million locations.** The 1 MiB LRU held 16
  indexes. In a cyclic scan each new admission evicted a later hit before
  it could be used. Processing those 16 hits first on each repeat saved
  2,820,564 logical bytes (25.0%). The paired time ratio of resident-first
  to ordinary LRU had a median of 1.077 [0.670, 1.696]. Compare these
  two controls directly within each block. Their separate medians against
  A are unsuitable for deriving that ratio.
- **Geometry matters.** With 500 frames per pack on mixed, the same
  1 MiB limit held 32 indexes. Serving them first cut 192 opens to 96
  and logical bytes from 5,792,256 to 2,896,128 on repeat scans.
  The paired time ratio was 0.574 [0.447, 0.931] there. Treat this
  four-block observation as a workload-specific signal.
- A and B both merge sorted keys across a resident segment. Even an
  all-hit cache cannot remove the scan cost. For the 64-pack million-entry
  case A took 27.08 ms per repeat at the median. Fully cached B took
  28.96 ms, with a paired B/A range crossing 1. Its median initial
  request took 87.84 ms. The two variants do different work on misses.

## Memory boundary

B stores 40,090,112 bytes of column and descriptor array contents at one
million entries. A stores 64,090,112. In this wide trace the 4 MiB cache
peaked at 4,010,496 bytes, bringing B to **42.06 MiB** against A's
**61.12 MiB**. Only 64 of 1,024 pack indexes were touched. The
[first study](REPO-INDEX-003-EVIDENCE-20261230-001.md) showed why
retaining all 1,024 can reverse that advantage. No universal byte
budget follows from the tested windows.

Admission evicts before loading. Retained metadata stayed within every
limit and exactly matched Python's predicted order and byte accounting.
At zero budget the cache retained zero bytes. One transient index used
up to 62,696 bytes on ceiling. Tests separately exercised a one-byte
shortfall, exact fit and a larger index bypassing a smaller resident.
The largest observed trace kept 64 source leases. Each cached index owns
one unbuffered read-only file handle and is bound to the verified table
for this trace. The accounting covers header, tail, wire index and inverse
array contents. Runtime objects, handles, reclaimable allocations,
grouping buffers, output, file pages and process RSS are separate costs.

## Workloads and validity

- Run `REPO-INDEX-003/RUN-20261230-002-5202f57-linux-x64` on clean
  `5202f57453de40e5f362ec24f72406ec98aa4e81` from 17:15:06 to 17:16:21
  UTC on 2026-12-30. [Recorded samples, ordered states, fingerprints
  and commands](data/REPO-INDEX-003-20261230-002/results.json).
- Same [scale input](REPO-PACK-001-EVIDENCE-20261230-004.md), full
  ordered source digests and complete direct answers. The independent
  Python decoder regenerated request keys and verified every source file.
  A separate byte LRU replay checked per-step state including evictions,
  oversize bypass, peak, final order and source count. Warmup checksums
  and counters were checked again at every measured step.
- The 36 logical batches counted once comprised 36,000 queries, 27,000
  logical hits and 29,055 locations. Each batch looked up 1,000 sorted
  unique full keys with 25% near misses. Nine cells and four measured
  blocks gave 1,296 checked timed answers. The first request of each
  cell is included separately. The only exclusions were development
  pilots and one warmup per cell. A pilot missing serialized metrics
  was fixed before measurement. Buffers were cleared before each timer.
- Linux x64 overlay, AMD EPYC 9V74, shared four-CPU quota and 32 GiB
  memory ceiling. .NET SDK 10.0.204, runtime 10.0.8, Release JIT with
  tiering off. Python 3.14.10 and libzstd 1.5.7. One serial worker per
  profile. This run uses positional FileStream reads on previously read
  files. Run 001 used mapped views and different requests. Do not compare
  their times as a change in performance.
- The measured Core and Repository binaries passed all 95 focused pack
  tests. The lab passed 38 Python tests and 44 unchanged Pack v1 vectors.
  Prior BLAKE3 pilot lookup projections also reproduced after the shared
  grouping refactor. Fixed24, production code and defaults are unchanged.

**Next for #145.** Measure reader and lookup together on a range source
with observed requests, bytes and latency. Vary working sets across the
byte boundary and include noncyclic traces and admission that resists
scans. Charge common indexes once. Compare sorted merge with sparse
point lookup when a small batch spans a large key range. Retain the
other [E3 follow-ups](REPO-INDEX-003-EVIDENCE-20261230-001.md).
These short observations on one local host cannot establish network
latency, a production default, concurrent cache behavior or billion-key
readiness.

## Complete measurements

Each cell begins empty. **First** is the median first-batch time in ms.
**Repeat** gives the median [minimum, maximum] of four block averages
over requests 2–4 in ms. **Ratio** is the within-block repeat time over
direct A, summarized the same way. Four blocks do not support tail
estimates. Hits and opens count groups on the three repeats combined,
excluding the initial fill. Read B is the logical metadata byte count
on those repeats. Peak B covers retained array contents for all four
requests. Direct A opens no per-pack metadata. Resident means the
resident-first order with the same LRU.

### 1,000,000 SHA-256 locations in 1,024 packs

**Repeat, 8 packs**

| Policy | Limit KiB | First | Repeat | Ratio | Hits | Opens | Read B | Peak B |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| A | — | 26.755 | 24.571 [20.264, 42.852] | 1.000 [1.000, 1.000] | 0 | 0 | 0 | 0 |
| LRU | 0 | 26.407 | 43.999 [24.421, 81.274] | 1.843 [1.023, 2.047] | 0 | 24 | 1,410,192 | 0 |
| LRU | 64 | 37.505 | 44.236 [29.728, 67.639] | 1.407 [1.152, 3.338] | 0 | 24 | 1,410,192 | 62,696 |
| Resident | 64 | 27.429 | 34.562 [26.405, 69.888] | 1.466 [1.045, 1.879] | 3 | 21 | 1,233,888 | 62,696 |
| LRU | 256 | 28.020 | 49.933 [33.517, 85.456] | 1.494 [1.396, 4.217] | 0 | 24 | 1,410,192 | 250,656 |
| Resident | 256 | 32.443 | 35.400 [22.389, 40.232] | 1.084 [0.938, 1.961] | 12 | 12 | 705,096 | 250,656 |
| LRU | 1024 | 44.687 | 25.139 [18.972, 28.764] | 0.991 [0.590, 1.138] | 24 | 0 | 0 | 501,312 |
| Resident | 1024 | 36.881 | 36.198 [18.711, 45.084] | 1.089 [0.784, 2.225] | 24 | 0 | 0 | 501,312 |
| LRU | 4096 | 31.180 | 27.586 [20.652, 37.556] | 0.903 [0.737, 1.853] | 24 | 0 | 0 | 501,312 |

**Sliding windows, 8 packs per batch**

| Policy | Limit KiB | First | Repeat | Ratio | Hits | Opens | Read B | Peak B |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| A | — | 42.496 | 37.174 [27.108, 62.993] | 1.000 [1.000, 1.000] | 0 | 0 | 0 | 0 |
| LRU | 0 | 36.528 | 36.640 [24.325, 44.705] | 1.009 [0.457, 1.292] | 0 | 24 | 1,409,832 | 0 |
| LRU | 64 | 41.176 | 46.906 [26.812, 59.286] | 1.499 [0.426, 1.533] | 0 | 24 | 1,409,832 | 62,696 |
| Resident | 64 | 29.802 | 37.422 [32.638, 49.358] | 1.215 [0.518, 1.237] | 2 | 22 | 1,292,376 | 62,696 |
| LRU | 256 | 36.631 | 33.822 [30.236, 88.701] | 1.092 [0.512, 2.223] | 0 | 24 | 1,409,832 | 250,656 |
| Resident | 256 | 40.888 | 35.355 [29.477, 50.673] | 1.032 [0.589, 1.270] | 9 | 15 | 881,220 | 250,720 |
| LRU | 1024 | 38.145 | 41.095 [24.705, 52.811] | 0.990 [0.838, 1.147] | 20 | 4 | 234,912 | 751,840 |
| Resident | 1024 | 57.910 | 37.690 [30.090, 42.677] | 0.890 [0.677, 1.447] | 20 | 4 | 234,912 | 751,840 |
| LRU | 4096 | 45.782 | 32.093 [29.874, 51.358] | 1.040 [0.497, 1.287] | 20 | 4 | 234,912 | 751,840 |

**Wide scan, 64 packs**

| Policy | Limit KiB | First | Repeat | Ratio | Hits | Opens | Read B | Peak B |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| A | — | 31.465 | 27.083 [18.542, 34.845] | 1.000 [1.000, 1.000] | 0 | 0 | 0 | 0 |
| LRU | 0 | 74.819 | 56.808 [50.481, 63.874] | 2.300 [1.604, 2.726] | 0 | 192 | 11,281,536 | 0 |
| LRU | 64 | 60.676 | 66.898 [52.028, 109.686] | 2.913 [1.493, 4.681] | 0 | 192 | 11,281,536 | 62,696 |
| Resident | 64 | 97.820 | 62.560 [59.251, 87.447] | 2.585 [1.928, 3.387] | 3 | 189 | 11,105,172 | 62,696 |
| LRU | 256 | 66.657 | 78.956 [62.749, 82.160] | 2.820 [2.042, 4.431] | 0 | 192 | 11,281,536 | 250,784 |
| Resident | 256 | 65.205 | 70.554 [51.289, 78.582] | 2.499 [1.669, 4.238] | 12 | 180 | 10,576,320 | 250,784 |
| LRU | 1024 | 68.163 | 65.003 [53.523, 83.039] | 2.740 [1.536, 3.801] | 0 | 192 | 11,281,536 | 1,002,816 |
| Resident | 1024 | 58.464 | 76.432 [47.193, 90.781] | 2.575 [2.137, 3.720] | 48 | 144 | 8,460,972 | 1,002,816 |
| LRU | 4096 | 87.838 | 28.964 [26.079, 37.038] | 1.188 [0.883, 1.406] | 192 | 0 | 0 | 4,010,496 |

### 64,000 SHA-256 locations in 128 packs

**Repeat, 8 packs**

| Policy | Limit KiB | First | Repeat | Ratio | Hits | Opens | Read B | Peak B |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| A | — | 2.088 | 2.351 [1.797, 2.590] | 1.000 [1.000, 1.000] | 0 | 0 | 0 | 0 |
| LRU | 0 | 9.909 | 11.344 [5.386, 37.779] | 4.533 [2.329, 21.024] | 0 | 24 | 724,032 | 0 |
| LRU | 64 | 10.709 | 12.581 [5.546, 45.034] | 5.070 [2.399, 25.061] | 0 | 24 | 724,032 | 64,336 |
| Resident | 64 | 7.670 | 5.441 [4.477, 11.061] | 2.598 [1.729, 4.784] | 6 | 18 | 543,024 | 64,336 |
| LRU | 256 | 6.664 | 1.680 [1.086, 2.832] | 0.744 [0.454, 1.225] | 24 | 0 | 0 | 257,344 |
| Resident | 256 | 5.583 | 2.355 [1.349, 8.918] | 0.952 [0.751, 3.731] | 24 | 0 | 0 | 257,344 |
| LRU | 1024 | 7.557 | 2.555 [1.878, 3.064] | 1.089 [0.725, 1.705] | 24 | 0 | 0 | 257,344 |
| Resident | 1024 | 6.176 | 2.612 [1.534, 3.607] | 1.095 [0.784, 1.560] | 24 | 0 | 0 | 257,344 |
| LRU | 4096 | 10.992 | 2.666 [1.480, 4.047] | 1.067 [0.619, 2.252] | 24 | 0 | 0 | 257,344 |

**Sliding windows, 8 packs per batch**

| Policy | Limit KiB | First | Repeat | Ratio | Hits | Opens | Read B | Peak B |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| A | — | 2.483 | 1.990 [1.341, 4.632] | 1.000 [1.000, 1.000] | 0 | 0 | 0 | 0 |
| LRU | 0 | 4.930 | 4.743 [3.429, 7.584] | 1.987 [1.201, 5.655] | 0 | 24 | 724,032 | 0 |
| LRU | 64 | 3.328 | 7.437 [3.146, 9.647] | 2.219 [2.082, 6.879] | 0 | 24 | 724,032 | 64,336 |
| Resident | 64 | 6.515 | 5.030 [2.992, 12.645] | 2.992 [1.158, 4.112] | 5 | 19 | 573,192 | 64,336 |
| LRU | 256 | 7.377 | 5.974 [2.972, 9.010] | 2.313 [1.945, 4.097] | 12 | 12 | 362,016 | 257,344 |
| Resident | 256 | 4.267 | 4.893 [2.118, 8.601] | 1.852 [1.479, 3.330] | 16 | 8 | 241,344 | 257,344 |
| LRU | 1024 | 5.254 | 1.991 [1.795, 3.875] | 1.061 [0.798, 1.432] | 20 | 4 | 120,672 | 386,016 |
| Resident | 1024 | 6.345 | 4.447 [1.986, 7.560] | 1.558 [1.422, 2.672] | 20 | 4 | 120,672 | 386,016 |
| LRU | 4096 | 6.309 | 3.590 [2.213, 6.872] | 1.956 [0.867, 2.661] | 20 | 4 | 120,672 | 386,016 |

**Wide scan, 64 packs**

| Policy | Limit KiB | First | Repeat | Ratio | Hits | Opens | Read B | Peak B |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| A | — | 2.277 | 1.706 [1.217, 2.279] | 1.000 [1.000, 1.000] | 0 | 0 | 0 | 0 |
| LRU | 0 | 16.032 | 19.563 [17.246, 22.917] | 12.118 [7.566, 17.904] | 0 | 192 | 5,792,256 | 0 |
| LRU | 64 | 19.599 | 20.510 [17.240, 27.677] | 13.745 [7.563, 18.208] | 0 | 192 | 5,792,256 | 64,336 |
| Resident | 64 | 18.964 | 21.802 [15.842, 24.921] | 14.539 [6.950, 15.957] | 6 | 186 | 5,611,248 | 64,336 |
| LRU | 256 | 21.511 | 26.456 [16.624, 33.881] | 15.780 [8.750, 21.688] | 0 | 192 | 5,792,256 | 257,344 |
| Resident | 256 | 22.695 | 18.399 [14.375, 19.860] | 11.103 [6.306, 16.021] | 24 | 168 | 5,068,224 | 257,344 |
| LRU | 1024 | 25.674 | 23.806 [22.645, 33.214] | 16.223 [10.495, 19.465] | 0 | 192 | 5,792,256 | 1,029,376 |
| Resident | 1024 | 26.915 | 16.390 [10.590, 22.280] | 9.238 [7.530, 11.272] | 96 | 96 | 2,896,128 | 1,029,376 |
| LRU | 4096 | 24.713 | 2.365 [1.535, 4.429] | 1.709 [0.673, 2.340] | 192 | 0 | 0 | 2,058,752 |

### 4,000 BLAKE3 locations in 16 packs

**Repeat, 8 packs**

| Policy | Limit KiB | First | Repeat | Ratio | Hits | Opens | Read B | Peak B |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| A | — | 0.490 | 0.390 [0.135, 0.555] | 1.000 [1.000, 1.000] | 0 | 0 | 0 | 0 |
| LRU | 0 | 5.808 | 6.728 [3.936, 12.143] | 26.676 [7.089, 31.910] | 0 | 24 | 364,032 | 0 |
| LRU | 64 | 7.241 | 7.497 [4.227, 9.173] | 19.958 [7.614, 63.197] | 0 | 24 | 364,032 | 64,672 |
| Resident | 64 | 8.200 | 3.665 [1.743, 5.525] | 8.184 [4.371, 40.808] | 12 | 12 | 182,016 | 64,672 |
| LRU | 256 | 5.748 | 0.513 [0.176, 0.899] | 1.559 [0.316, 5.344] | 24 | 0 | 0 | 129,344 |
| Resident | 256 | 4.574 | 0.687 [0.393, 2.292] | 3.388 [0.932, 6.319] | 24 | 0 | 0 | 129,344 |
| LRU | 1024 | 4.788 | 0.426 [0.154, 0.745] | 1.419 [0.373, 1.867] | 24 | 0 | 0 | 129,344 |
| Resident | 1024 | 4.878 | 0.210 [0.158, 3.672] | 0.922 [0.412, 6.615] | 24 | 0 | 0 | 129,344 |
| LRU | 4096 | 7.165 | 1.073 [0.433, 1.544] | 2.398 [1.139, 9.915] | 24 | 0 | 0 | 129,344 |

**Sliding windows, 8 packs per batch**

| Policy | Limit KiB | First | Repeat | Ratio | Hits | Opens | Read B | Peak B |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| A | — | 0.192 | 0.470 [0.175, 0.616] | 1.000 [1.000, 1.000] | 0 | 0 | 0 | 0 |
| LRU | 0 | 3.761 | 3.539 [2.035, 7.577] | 9.060 [5.627, 19.678] | 0 | 24 | 364,032 | 0 |
| LRU | 64 | 2.760 | 6.198 [4.511, 7.781] | 14.608 [8.119, 39.082] | 0 | 24 | 364,032 | 64,672 |
| Resident | 64 | 2.493 | 3.586 [2.299, 7.149] | 6.193 [5.856, 40.807] | 9 | 15 | 227,520 | 64,672 |
| LRU | 256 | 4.676 | 1.472 [0.741, 2.686] | 4.512 [1.203, 7.590] | 20 | 4 | 60,672 | 194,016 |
| Resident | 256 | 3.735 | 1.615 [0.597, 5.333] | 5.575 [1.044, 14.767] | 20 | 4 | 60,672 | 194,016 |
| LRU | 1024 | 2.106 | 0.826 [0.415, 1.676] | 2.046 [1.069, 5.670] | 20 | 4 | 60,672 | 194,016 |
| Resident | 1024 | 3.890 | 1.351 [0.423, 1.615] | 3.515 [0.687, 6.434] | 20 | 4 | 60,672 | 194,016 |
| LRU | 4096 | 3.884 | 0.974 [0.590, 3.588] | 3.899 [0.958, 6.457] | 20 | 4 | 60,672 | 194,016 |

**Wide scan, 16 packs**

| Policy | Limit KiB | First | Repeat | Ratio | Hits | Opens | Read B | Peak B |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| A | — | 0.815 | 0.287 [0.112, 1.085] | 1.000 [1.000, 1.000] | 0 | 0 | 0 | 0 |
| LRU | 0 | 9.832 | 7.976 [2.583, 8.961] | 20.139 [8.262, 67.783] | 0 | 48 | 728,064 | 0 |
| LRU | 64 | 9.520 | 13.851 [5.646, 20.694] | 44.854 [8.044, 184.169] | 0 | 48 | 728,064 | 64,672 |
| Resident | 64 | 7.654 | 6.455 [2.403, 14.416] | 38.862 [2.216, 66.726] | 12 | 36 | 546,048 | 64,672 |
| LRU | 256 | 10.530 | 0.790 [0.172, 1.354] | 2.217 [1.099, 3.456] | 48 | 0 | 0 | 258,688 |
| Resident | 256 | 5.886 | 0.289 [0.166, 0.555] | 1.164 [0.153, 4.939] | 48 | 0 | 0 | 258,688 |
| LRU | 1024 | 8.154 | 0.794 [0.180, 1.371] | 2.269 [0.517, 9.142] | 48 | 0 | 0 | 258,688 |
| Resident | 1024 | 6.005 | 0.656 [0.218, 6.494] | 4.812 [0.405, 14.227] | 48 | 0 | 0 | 258,688 |
| LRU | 4096 | 2.909 | 0.378 [0.169, 1.320] | 1.346 [0.371, 11.252] | 48 | 0 | 0 | 258,688 |
