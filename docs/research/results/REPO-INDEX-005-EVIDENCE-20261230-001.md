# REPO-INDEX-005 · Sparse BatchLocate on a resident segment

**REPO-INDEX-005/EVIDENCE-20261230-001** · Refs #145, #148 · RUNNING

**Keep adaptive search in the lab. DEFER production selection.**
Direct A remains the baseline. At one million keys, adaptive lookup won
each of the four paired blocks at 8, 32, 128 and 1,000 requests for
both A and warm indirect B. This meets the [preregistered rule](../../../tools/repository-pack-lab/V1-BATCH.md).
The benefit narrowed at 10,000 queries and when opening indexes.
There is no new persisted structure, Pack v1 change or catalog decision.

## What changed

The original batch path advances linearly from key zero to the last
request. A pair of keys near the high end of a large segment can make
that path touch nearly the entire column. The new path advances from
the previous cursor with exponentially growing steps and takes the
lower bound in the resulting interval. It uses the same method for
sparse parent ordinals, finding the **first** equal parent to keep all
copies. A hit requires the suite and all 256 bits. The ordered,
deduplicated query contract is unchanged.

At one million keys, 2 to 31,250 queries use this path. One point
keeps binary search. Denser batches retain sequential merge. Indirect B
also sorts just the returned (pack, output position) pairs for up to
32 locations on the 1,024-pack profile. It keeps counting sort for
larger outputs. This second change affects B at 32 queries here, where
there were 24 locations. Both variants visit packs in the same order.
The 128- and 1,000-key mixed-hit comparisons on this profile change
only key lookup.

There is no per-key accelerator. During the existing construction pass
the lab records the largest number of additional copies of any key.
For 32 requests on mixed, each result buffer now needs at most 64
positions, down from 6,432 when it reserved every alternative in the
segment. Both measured algorithms use this bound. Allocation and
clearing are outside the timer, so the timings do not quantify this
memory change. The two old E3 commands explicitly retain their original
search and grouping policies.

## Interpretation

- **One million keys, 1,000 requests.** Direct A fell from 25.09 to
  1.76 ms. Warm B fell from 27.23 to 4.08 ms. Median paired speedups
  were 14.16× and 6.82×. There were 750 hits across 64 packs. Only
  the common sorted key search changed for these requests.
- **Metadata opens.** With an empty 4 MiB cache B took 52.73 and
  26.49 ms respectively, a paired median of 1.78×. Both opened 64
  pack indexes and requested 3,760,512 logical metadata bytes, retaining
  4,010,496 bytes of array contents. Warm B opened zero additional
  indexes. The filesystem was already primed for all cells. No payload
  reads, device-cold measurements or remote requests were timed.
- **Denser requests.** At 10,000 queries on one million keys, A and
  warm B still improved in all four blocks, with paired medians of
  1.64× and 1.72×. On 57,600 distinct keys (mixed) at 1,000 queries
  one of four direct blocks lost. Empty B on mixed at 1,000 queries
  had a paired median near parity, with a higher median absolute time
  for adaptive. Several dense and point controls ran the same lookup
  and still varied widely. Those controls, the sub-microsecond calls,
  and the small sample preclude a precise threshold or tail estimate.
- **Follow-up.** Test the crossover on clustered and dispersed requests
  with larger batches near the 1/32 rule and independent query sets.
  Compare against bounded prefix buckets including their construction
  and memory costs. Charge segment loading, query preparation, cache
  shares with the payload reader and actual range requests in the next
  end-to-end test. Retain the outstanding [scheduling and scale work](../REPOSITORY-SIMILARITY-SYSTEMS-ROADMAP-20261205.md).
  The full #145 and #148 gates remain open.

## Reproduction and checks

- Run `REPO-INDEX-005/RUN-20261230-001-9380c6e-linux-x64`, clean
  `9380c6e22a4d193ab80beb17560baf3d91e6289d`, 2026-12-30
  17:54:58–17:55:47 UTC. [Samples, hashes, source binding and environment](data/REPO-INDEX-005-20261230-001/results.json).
  The linked protocol includes the build, regeneration and offline audit.
- Same [six-set scale source](REPO-PACK-001-EVIDENCE-20261230-004.md),
  using blake, mixed and ceiling as in the
  [preceding cache study](REPO-INDEX-003-EVIDENCE-20261230-002.md).
  The 1,000-key ordered answers and pack groups matched its wide trace.
  The original E3 BLAKE3 projections and cache state checks also passed.
- Three fresh serial processes on a shared Linux x64 host, AMD EPYC
  9V74, four-CPU quota and 32 GiB memory ceiling, overlay filesystem.
  Release JIT with tiering disabled, SDK 10.0.204, runtime 10.0.8,
  Python 3.14.10 and libzstd 1.5.7. Repeated queries cover a subset of
  the available packs. They measure steady resident key lookup.
- 26 logical batches counted once gave 24,281 requests, 18,021 hits
  and 19,187 locations. The independent Python decoder verified each
  source pack and regenerated complete answers. The C# worker checked
  every timed call against direct merge and matched the independent
  projection. Cache visits and states matched the replay. All 1,712
  timed calls across 58 cells and 232 paired blocks were retained.
  Exclusions were development trials, setup and the prescribed warmups.
- Per worker, 105 untimed synthetic batches covered long common prefixes,
  seven copies of a key, a wrong suite, empty and out-of-range queries,
  gaps and the dispatch boundary. Additional checks covered multiple
  hits in pack zero and both cache visit orders. The measured Core and
  Repository binaries passed all 95 focused pack tests. The lab passed
  40 Python tests and 44 unchanged Pack v1 vectors.

## All timings

Times are **microseconds per batch**. Each block contains four calls
per algorithm, or one for the empty-cache case. Times below are medians
of four block means. Speedup is the median [minimum, maximum] of four
paired original/adaptive ratios. A ratio
above one favors adaptive. A is direct, B warm is fully primed and
B empty starts with an empty metadata cache. Both B modes use the same
4 MiB byte ceiling. Q is the number of sorted distinct requests. Every
fourth is a near miss, excluding the explicit hit and miss batches.
The pairs label indicates compact pack grouping in B. It can also skip enumeration
when no matches exist. Controls with identical paths are included.

### 1,000,000 SHA-256 locations · 1,000,000 keys

| Q | Mode | Adaptive path | Locations | Original µs | Adaptive µs | Paired speedup |
|---:|---|---|---:|---:|---:|---:|
| 1 | A | point | 1 | 0.300 | 0.300 | 1.000 [1.000, 1.000] |
| 1 | B warm | point + pairs | 1 | 2.525 | 0.400 | 6.312 [5.938, 6.588] |
| 2 | A | jump | 2 | 24,287.925 | 3.762 | 6,168.236 [5,911.278, 28,491.233] |
| 2 | B warm | jump + pairs | 2 | 22,739.562 | 4.425 | 5,184.526 [2,670.283, 19,033.286] |
| 8 | A | jump | 6 | 21,404.738 | 10.200 | 2,045.471 [1,112.953, 2,344.871] |
| 8 | B warm | jump + pairs | 6 | 20,818.650 | 12.950 | 1,618.169 [447.474, 4,861.099] |
| 32 | A | jump | 24 | 21,863.037 | 35.188 | 633.910 [118.923, 1,746.681] |
| 32 | B warm | jump + pairs | 24 | 18,425.225 | 36.838 | 485.982 [46.503, 1,281.365] |
| 32 | B empty | jump + pairs | 24 | 31,407.700 | 7,878.300 | 3.990 [3.070, 5.207] |
| 128 | A | jump | 96 | 16,791.112 | 113.750 | 151.394 [124.236, 374.921] |
| 128 | B warm | jump | 96 | 20,186.250 | 293.012 | 75.207 [32.414, 131.962] |
| 1000 | A | jump | 750 | 25,091.450 | 1,755.262 | 14.158 [10.969, 47.068] |
| 1000 | B warm | jump | 750 | 27,227.613 | 4,082.787 | 6.821 [5.110, 8.397] |
| 1000 | B empty | jump | 750 | 52,730.650 | 26,488.550 | 1.779 [1.336, 3.001] |
| 10000 | A | jump | 7,500 | 20,554.162 | 12,754.138 | 1.637 [1.535, 2.078] |
| 10000 | B warm | jump | 7,500 | 27,777.600 | 15,890.375 | 1.723 [1.696, 1.933] |
| 128 hits | A | jump | 128 | 20,139.762 | 107.900 | 219.347 [169.898, 269.424] |
| 128 hits | B warm | jump | 128 | 16,027.225 | 130.950 | 123.453 [88.469, 195.483] |
| 128 misses | A | jump | 0 | 18,803.862 | 136.613 | 137.723 [76.224, 323.496] |
| 128 misses | B warm | jump + pairs | 0 | 24,875.100 | 241.050 | 105.519 [85.881, 607.072] |

### 64,000 SHA-256 locations · 57,600 keys

| Q | Mode | Adaptive path | Locations | Original µs | Adaptive µs | Paired speedup |
|---:|---|---|---:|---:|---:|---:|
| 1 | A | point | 2 | 0.300 | 0.300 | 1.000 [1.000, 1.167] |
| 1 | B warm | point + pairs | 2 | 0.900 | 0.512 | 1.600 [0.644, 1.905] |
| 2 | A | jump | 4 | 286.825 | 0.900 | 348.634 [280.211, 1,161.909] |
| 2 | B warm | jump + pairs | 4 | 311.462 | 1.512 | 253.882 [84.258, 586.930] |
| 8 | A | jump | 12 | 1,040.150 | 3.825 | 248.116 [111.262, 350.375] |
| 8 | B warm | jump | 12 | 904.325 | 5.125 | 162.276 [155.696, 232.000] |
| 32 | A | jump | 48 | 1,064.600 | 12.000 | 86.900 [60.909, 120.914] |
| 32 | B warm | jump | 48 | 1,311.188 | 15.850 | 58.069 [14.124, 235.537] |
| 32 | B empty | jump | 48 | 20,292.300 | 17,086.850 | 1.319 [0.745, 1.773] |
| 128 | A | jump | 120 | 1,891.963 | 37.475 | 35.031 [15.750, 65.197] |
| 128 | B warm | jump | 120 | 1,566.625 | 54.138 | 22.012 [14.048, 32.427] |
| 1000 | A | jump | 845 | 1,998.062 | 866.175 | 2.741 [0.837, 9.395] |
| 1000 | B warm | jump | 845 | 1,536.387 | 279.375 | 4.958 [2.952, 5.825] |
| 1000 | B empty | jump | 845 | 21,701.000 | 25,476.800 | 1.028 [0.472, 1.689] |
| 10000 | A | merge | 8,351 | 2,469.587 | 2,860.875 | 0.846 [0.644, 1.230] |
| 10000 | B warm | merge | 8,351 | 6,058.737 | 6,185.125 | 1.088 [0.700, 2.190] |
| 128 hits | A | jump | 160 | 1,061.838 | 45.950 | 23.699 [15.248, 35.481] |
| 128 hits | B warm | jump | 160 | 2,155.963 | 81.087 | 25.008 [4.181, 37.648] |
| 128 misses | A | jump | 0 | 1,149.125 | 31.212 | 35.898 [31.628, 45.342] |
| 128 misses | B warm | jump + pairs | 0 | 1,151.037 | 48.475 | 22.408 [19.599, 33.718] |

### 4,000 BLAKE3 locations · 3,600 keys

| Q | Mode | Adaptive path | Locations | Original µs | Adaptive µs | Paired speedup |
|---:|---|---|---:|---:|---:|---:|
| 1 | A | point | 2 | 0.300 | 0.213 | 1.438 [1.333, 5.100] |
| 1 | B warm | point | 2 | 0.512 | 0.500 | 1.025 [1.000, 1.250] |
| 2 | A | jump | 4 | 37.887 | 0.775 | 49.236 [23.292, 54.179] |
| 2 | B warm | jump | 4 | 45.550 | 1.050 | 44.290 [36.310, 67.500] |
| 8 | A | jump | 12 | 42.875 | 2.213 | 19.449 [19.292, 30.010] |
| 8 | B warm | jump | 12 | 47.800 | 3.200 | 14.272 [3.011, 15.647] |
| 32 | A | jump | 30 | 46.875 | 6.800 | 6.881 [6.454, 17.124] |
| 32 | B warm | jump | 30 | 70.737 | 8.150 | 8.724 [5.978, 43.586] |
| 32 | B empty | jump | 30 | 8,206.100 | 6,194.250 | 1.525 [0.077, 1.847] |
| 128 | A | merge | 110 | 85.412 | 83.938 | 1.055 [0.671, 1.148] |
| 128 | B warm | merge | 110 | 75.475 | 142.938 | 0.636 [0.272, 1.717] |
| 1000 | A | merge | 836 | 132.175 | 191.325 | 0.727 [0.420, 1.066] |
| 1000 | B warm | merge | 836 | 167.600 | 247.988 | 0.689 [0.461, 1.256] |
| 1000 | B empty | merge | 836 | 4,120.850 | 4,004.250 | 0.816 [0.308, 2.362] |
| 128 hits | A | merge | 144 | 97.325 | 63.875 | 1.514 [0.385, 2.246] |
| 128 hits | B warm | merge | 144 | 58.200 | 65.263 | 0.890 [0.431, 0.981] |
| 128 misses | A | merge | 0 | 51.587 | 49.600 | 1.062 [0.934, 1.804] |
| 128 misses | B warm | merge + pairs | 0 | 51.800 | 48.538 | 1.043 [0.578, 2.339] |
