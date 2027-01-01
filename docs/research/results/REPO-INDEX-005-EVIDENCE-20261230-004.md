# REPO-INDEX-005 · Where warm indirect BatchLocate spends its time

**REPO-INDEX-005/EVIDENCE-20261230-004** · Refs #145, #148 · RUNNING

**Investigate verified frame lookup first. Keep direct A as the baseline.**
On all 16 original workloads and at all five pack counts for each Q,
the largest median component after search in diagnostic B was gathering
verified locations. The same held in five additional cases with actual
Raw and zstd copies. This clears the [follow-up rule](../../../tools/repository-pack-lab/V1-STAGES.md).
Production selection remains deferred. Gap32 stays a lab comparator.
Fixed24, persisted identities and production code are unchanged.

## Replaying the 74.7% result

The [earlier run](REPO-INDEX-005-EVIDENCE-20261230-003.md) timed a
single interval after matching rows. We replayed its 16 inputs with
the same Gap32 search, same pack set and identical ordered answers.
Across 96 calls per mode the median post-search fraction moved from
**74.65% to 74.43%** in warm B and from **36.36% to 36.28%** in A.
The new B control still writes each verified location directly to its
output position. Its additional clock after grouping lets us measure
that portion of the original algorithm separately.

| Mode and denominator | Search | Group | Visits and control | Gather | Scatter | Combined resolution |
|---|---:|---:|---:|---:|---:|---:|
| Fused B, full call | 26.14% | 1.71% | — | — | — | 72.15% |
| Fused B, after search | — | 2.43% | — | — | — | 97.57% |
| Diagnostic B, full call | 24.24% | 1.83% | 3.22% | 60.16% | 10.54% | — |
| Diagnostic B, after search | — | 2.56% | 4.21% | 79.41% | 13.83% | — |

These are **means of per-call fractions** so components add to 100%
before rounding. The headline uses a median to match run 004. Only
the original 16 cases enter both calculations.

- Grouping counts rows per pack and fills the permutation.
- Gather follows matches and ordinals through `PackIndex.At`, including
  the inverse mapping, 32-byte ID and Fixed24 entry. It checks the full
  object key and pack identity, constructs a location and writes it to
  one reusable pack-sized buffer. Timing includes loading inputs and
  temporary stores. It cannot isolate the cost of the directory itself.
- Scatter copies locations from scratch to the correct output slots.
  The residual includes traversal, LRU visits, callbacks, bookkeeping
  and clock overhead. Attributing it entirely to LRU would overstate
  the evidence.
- The split needs three timestamps per visited pack and another loop.
  On the replays the median paired diagnostic/fused time was **1.213×**
  after search (range 0.318–4.248) and **1.160×** overall (0.404–4.130).
  Timing noise and changed memory traffic both affect this comparison.
  Applying the diagnostic fractions to the historical 74.7% would give
  unwarranted precision.

## Fixed Q, varying the number of touched packs

Each size has 25% misses. With 32,000 queries, 24,000 hit locations
change from 375 per touched pack on average to 23.44. For 48,000 the
36,000 locations change from 562.5 to 35.16. All 1,024 pack indexes
remain resident. The charge associated with the touched subset runs
from about 4.01 MB to 64.17 MB. The charge counts complete indexes.
We did not measure actual memory traffic.

**No consistent monotonic dependence on P.** In fused B, increasing P
from 64 to 1,024 changed median post-search time from 21.92 to 28.03 ms
at 32k and from 48.65 to 40.47 ms at 48k. Comparing the endpoints
within each of the six blocks, the larger P took longer in only four
and three blocks respectively. At 48k the median of those six ratios
was 1.034 despite the reversed direction of the marginal medians.
Both the IDs and their locality change across P. The results cannot
support a per-pack price or a dispatch threshold.

At the endpoints, median diagnostic residuals rose from 0.169 to
0.863 ms at 32k and from 0.281 to 1.171 ms at 48k. The residual was
only 0.9–3.5% of post-search time on average by cell. Gather took
74.9–83.2%. Search itself takes a larger share on full-range queries
than on the original mix. Fused B median post-search fractions across
these five widths were 49.73% at 32k and 56.61% at 48k.

### Reading the tables

A is direct, B is warm fused, D is warm diagnostic. All times are
medians in ms per call. Post is total minus search per call. Rows/pack
is the observed minimum and maximum across nonempty groups. The last
two columns of each first table are medians of **paired** ratios by
block. The last column also gives the minimum and maximum. A ratio
above one means the numerator took longer. Ratios of the displayed
medians can differ. The second table contains D timings followed by
mean fractions of D post-search time. Component medians need not sum to
the median total. Each row has six observations per mode.

| Q | P | Rows/pack | A | B | B post | B group | D | B/A | D/B post [range] |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 32,000 | 64 | 347–394 | 39.52 | 39.39 | 21.92 | 2.56 | 42.67 | 1.21 | 0.917 [0.664, 1.641] |
| 32,000 | 128 | 168–207 | 31.51 | 43.93 | 19.42 | 2.67 | 53.64 | 1.54 | 1.571 [0.569, 2.234] |
| 32,000 | 256 | 79–106 | 31.15 | 45.73 | 23.84 | 2.37 | 52.33 | 1.38 | 1.188 [1.044, 1.562] |
| 32,000 | 512 | 36–57 | 32.84 | 52.42 | 22.92 | 1.97 | 60.36 | 1.59 | 1.620 [1.267, 1.958] |
| 32,000 | 1,024 | 15–30 | 31.05 | 51.91 | 28.03 | 2.18 | 53.36 | 1.83 | 1.072 [0.356, 1.320] |
| 48,000 | 64 | 539–588 | 65.16 | 86.52 | 48.65 | 2.24 | 87.86 | 1.40 | 1.258 [0.534, 4.408] |
| 48,000 | 128 | 261–301 | 45.70 | 61.46 | 33.91 | 2.89 | 97.14 | 1.42 | 1.377 [1.042, 2.857] |
| 48,000 | 256 | 123–155 | 44.79 | 56.35 | 29.10 | 2.34 | 63.54 | 1.21 | 1.310 [0.634, 1.718] |
| 48,000 | 512 | 60–80 | 41.47 | 68.10 | 39.38 | 2.11 | 65.80 | 1.51 | 1.072 [0.662, 1.969] |
| 48,000 | 1,024 | 26–43 | 38.57 | 72.65 | 40.47 | 1.70 | 84.46 | 1.83 | 1.612 [0.629, 2.637] |

| Q | P | Search | Group | Residual | Gather | Scatter | Group % | Residual % | Gather % | Scatter % |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 32,000 | 64 | 22.808 | 1.752 | 0.169 | 14.546 | 2.915 | 9.4 | 1.2 | 74.9 | 14.4 |
| 32,000 | 128 | 28.208 | 1.764 | 0.245 | 20.133 | 3.066 | 8.3 | 0.9 | 78.5 | 12.3 |
| 32,000 | 256 | 23.547 | 1.361 | 0.446 | 21.124 | 3.470 | 6.2 | 1.6 | 79.5 | 12.7 |
| 32,000 | 512 | 27.041 | 2.214 | 0.478 | 26.746 | 5.244 | 8.0 | 1.6 | 76.9 | 13.5 |
| 32,000 | 1,024 | 24.758 | 2.270 | 0.863 | 22.885 | 2.900 | 8.4 | 3.5 | 77.9 | 10.3 |
| 48,000 | 64 | 32.666 | 2.861 | 0.281 | 38.870 | 8.218 | 7.3 | 1.5 | 76.9 | 14.2 |
| 48,000 | 128 | 37.080 | 3.004 | 0.972 | 48.452 | 7.459 | 5.7 | 2.7 | 78.1 | 13.5 |
| 48,000 | 256 | 28.744 | 1.614 | 0.309 | 31.258 | 3.630 | 5.6 | 1.0 | 83.2 | 10.3 |
| 48,000 | 512 | 24.745 | 2.431 | 0.581 | 30.555 | 5.393 | 5.7 | 1.6 | 78.3 | 14.4 |
| 48,000 | 1,024 | 31.858 | 2.654 | 1.171 | 41.079 | 7.458 | 4.9 | 2.4 | 81.3 | 11.4 |

## Original shapes, all 1,024 packs

Spread is shared with the full-width points above. It was timed once
per block and mode. Each case has one physical row per hit. For the
shape boundaries see the [original protocol](../../../tools/repository-pack-lab/V1-FANOUT.md).

| Q | Shape | A | B | B post | B group | D | B/A | D/B post [range] |
|---:|---|---:|---:|---:|---:|---:|---:|---:|
| 32,000 | head | 17.28 | 40.56 | 29.68 | 0.41 | 57.03 | 2.43 | 1.346 [1.218, 2.711] |
| 32,000 | middle | 18.02 | 38.40 | 29.04 | 0.51 | 43.74 | 2.55 | 1.244 [0.862, 1.943] |
| 32,000 | high | 17.74 | 23.74 | 16.05 | 0.23 | 34.50 | 1.78 | 1.481 [1.160, 3.147] |
| 32,000 | edges | 13.28 | 24.99 | 18.86 | 0.21 | 35.69 | 2.28 | 1.169 [0.649, 1.719] |
| 32,000 | eight | 16.67 | 30.20 | 22.07 | 0.23 | 33.21 | 1.75 | 1.233 [0.659, 1.788] |
| 32,000 | stripes | 13.19 | 30.59 | 21.48 | 0.28 | 33.39 | 2.22 | 1.017 [0.777, 1.785] |
| 32,000 | islands | 15.01 | 34.56 | 25.93 | 1.02 | 33.39 | 2.60 | 1.076 [0.705, 1.281] |
| 32,000 | spread | 31.05 | 51.91 | 28.03 | 2.18 | 53.36 | 1.83 | 1.072 [0.356, 1.320] |
| 48,000 | head | 17.91 | 50.57 | 40.49 | 0.28 | 58.27 | 2.58 | 1.145 [0.902, 1.697] |
| 48,000 | middle | 12.82 | 41.24 | 31.44 | 0.29 | 58.56 | 3.30 | 1.220 [0.318, 1.544] |
| 48,000 | high | 13.77 | 42.14 | 33.49 | 0.64 | 42.07 | 2.66 | 1.018 [0.409, 2.476] |
| 48,000 | edges | 16.20 | 45.63 | 35.51 | 0.49 | 52.35 | 3.28 | 1.125 [0.955, 1.687] |
| 48,000 | eight | 13.80 | 47.87 | 39.71 | 0.31 | 47.41 | 3.39 | 1.005 [0.820, 1.701] |
| 48,000 | stripes | 16.45 | 41.82 | 33.46 | 0.36 | 63.06 | 3.24 | 1.405 [1.068, 4.248] |
| 48,000 | islands | 15.53 | 53.40 | 41.60 | 0.86 | 57.29 | 2.92 | 1.353 [0.947, 1.764] |
| 48,000 | spread | 38.57 | 72.65 | 40.47 | 1.70 | 84.46 | 1.83 | 1.612 [0.629, 2.637] |

| Q | Shape | Search | Group | Residual | Gather | Scatter | Group % | Residual % | Gather % | Scatter % |
|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 32,000 | head | 14.563 | 0.644 | 1.612 | 36.855 | 5.609 | 1.5 | 4.0 | 81.5 | 13.1 |
| 32,000 | middle | 10.344 | 0.209 | 1.261 | 27.861 | 6.571 | 0.9 | 5.6 | 77.1 | 16.5 |
| 32,000 | high | 7.626 | 0.410 | 1.217 | 22.080 | 3.925 | 1.5 | 4.5 | 80.9 | 13.2 |
| 32,000 | edges | 7.981 | 0.239 | 1.254 | 22.212 | 4.190 | 0.9 | 5.3 | 79.6 | 14.2 |
| 32,000 | eight | 7.260 | 0.375 | 1.671 | 19.398 | 3.675 | 1.7 | 6.1 | 77.3 | 14.9 |
| 32,000 | stripes | 7.205 | 0.293 | 0.782 | 19.779 | 4.049 | 1.5 | 3.0 | 81.2 | 14.4 |
| 32,000 | islands | 7.201 | 0.938 | 1.150 | 20.200 | 2.821 | 6.3 | 5.9 | 76.2 | 11.7 |
| 32,000 | spread | 24.758 | 2.270 | 0.863 | 22.885 | 2.900 | 8.4 | 3.5 | 77.9 | 10.3 |
| 48,000 | head | 10.987 | 0.482 | 1.448 | 36.763 | 6.047 | 1.5 | 4.4 | 79.3 | 14.8 |
| 48,000 | middle | 12.554 | 0.745 | 1.016 | 35.981 | 7.511 | 1.7 | 2.7 | 80.0 | 15.6 |
| 48,000 | high | 8.729 | 0.380 | 1.138 | 25.576 | 5.983 | 1.9 | 4.7 | 78.4 | 15.0 |
| 48,000 | edges | 11.829 | 0.298 | 0.895 | 36.007 | 5.524 | 0.7 | 2.5 | 82.4 | 14.3 |
| 48,000 | eight | 11.988 | 1.020 | 0.990 | 30.255 | 5.102 | 3.3 | 3.3 | 81.0 | 12.5 |
| 48,000 | stripes | 11.407 | 0.737 | 2.767 | 41.466 | 7.195 | 1.8 | 5.4 | 78.8 | 14.0 |
| 48,000 | islands | 8.414 | 1.013 | 1.431 | 37.157 | 7.737 | 2.4 | 4.3 | 77.7 | 15.6 |
| 48,000 | spread | 31.858 | 2.654 | 1.171 | 41.079 | 7.458 | 4.9 | 2.4 | 81.3 | 11.4 |

## Supplementary check with alternate locations

Run 006 uses a separate 57,600-key segment with 64,000 locations in
128 packs. All windows include complete pairs of numbered files. Hits
stay fixed at 24,000 or 36,000. The five workloads returned 160,096
physical rows across 144,000 hits, counting each input once. These
include 16,096 additional locations. Every ordered output matched
the independent decoder, including encoding and physical coordinates.

Gather accounted for 73.33% of D post-search time on average. Scatter
took 23.62%, grouping 2.06% and the residual 0.99%. The median D/B
post ratio was 1.197 (0.480–1.900). Index size, pack geometry, IDs and
output counts differ from run 005. The higher scatter share here
does not isolate a copy or codec penalty.

| Q | P | Locations | Rows/pack | A | B | B post | B group | D | B/A | D/B post [range] |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 32,000 | 80 | 26,661 | 310–355 | 4.73 | 11.35 | 8.90 | 0.16 | 14.29 | 2.59 | 1.410 [0.989, 1.865] |
| 32,000 | 96 | 26,685 | 261–297 | 5.63 | 14.25 | 11.73 | 0.14 | 16.04 | 2.67 | 1.134 [0.480, 1.900] |
| 32,000 | 128 | 26,665 | 190–226 | 3.94 | 11.83 | 9.21 | 0.15 | 11.74 | 3.05 | 0.963 [0.527, 1.398] |
| 48,000 | 112 | 40,056 | 335–386 | 5.39 | 19.13 | 16.96 | 0.23 | 20.95 | 3.24 | 1.100 [0.770, 1.464] |
| 48,000 | 128 | 40,029 | 293–336 | 4.16 | 17.87 | 15.41 | 0.31 | 19.55 | 4.43 | 1.236 [0.597, 1.827] |

| Q | P | Locations | Search | Group | Residual | Gather | Scatter | Group % | Residual % | Gather % | Scatter % |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 32,000 | 80 | 26,661 | 2.839 | 0.172 | 0.102 | 8.524 | 2.435 | 1.7 | 1.1 | 73.6 | 23.5 |
| 32,000 | 96 | 26,685 | 2.608 | 0.186 | 0.088 | 9.444 | 2.758 | 2.1 | 1.0 | 74.5 | 22.5 |
| 32,000 | 128 | 26,665 | 2.541 | 0.267 | 0.107 | 6.744 | 2.263 | 2.8 | 1.2 | 71.2 | 24.8 |
| 48,000 | 112 | 40,056 | 2.640 | 0.311 | 0.116 | 13.463 | 4.213 | 1.8 | 0.9 | 73.7 | 23.6 |
| 48,000 | 128 | 40,029 | 2.381 | 0.223 | 0.119 | 12.596 | 4.497 | 1.9 | 0.8 | 73.6 | 23.7 |

## Evidence and limits

| Run | Source commit | Cases | Timed calls | Warmups | Cache visits | Resident charge | D scratch body |
|---|---|---:|---:|---:|---:|---:|---:|
| [005](data/REPO-INDEX-005-20261230-005/results.json) | `d2f8dd8e57f1cd08bacfdd0804d89a10ecaf2fc5` | 24 | 432 | 72 | 256,256 | 64,172,032 B | 101,608 B |
| [006](data/REPO-INDEX-005-20261230-006/results.json) | `66b0cf5f43fc36315d89c1f5a689469b653af287` | 5 | 90 | 15 | 7,616 | 4,117,504 B | 52,000 B |

Both runs used Linux x64, AMD EPYC 9V74, .NET 10.0.8 Release JIT with
tiering off and Python 3.14.10. Rebuilding and verifying the fixtures
and projecting answers were outside the timed interval. All 174 timed
D calls had gather as the largest component after search. The paired
median B/A total exceeded one in all 29 cases. We retained outliers.
Six blocks on one shared host provide directional evidence only.

The independent decoder verified 1,064,000 physical frames in total.
Every B and D call checked the location projection, touched groups and
cache state. Visits include warmups. No new opens, bypasses or evictions
after priming. The 64 MiB limit is an index charge budget. Scratch
sizes are 977 or 500 rows of 104 bytes, excluding array headers. This
study leaves RSS, cold I/O, payload reads, NativeAOT speed, larger
segments and multi-segment queries open.

The retained manifests bind the source tree at measurement time and
the exact binaries used. Both builds preceded their source commits.
The .NET build revision embedded in the libraries was `5baf20f` for
005 and `d2f8dd8` for 006. Rebuilding the same sources on a later
commit can therefore change binary hashes. The 95 focused Pack tests
passed against each measured pair of Core and Repository DLLs. All 44
Pack vectors verified. No full solution or NativeAOT run was scheduled
for this short lab comparison.

Recheck the retained results without new measurements.

```bash
lab=tools/repository-pack-lab
base=docs/research/results/data/REPO-INDEX-005-20261230
python3.14 -B "$lab/v1_stages.py" "$base-005" --audit --fanout "$base-004"
python3.14 -B "$lab/v1_stages.py" "$base-006" --audit
python3.14 -B -m unittest discover -s "$lab" -p 'test_*.py'
```

## Next comparison

1. Compare ordinary fused B with a version carrying frame ordinals and
   output positions together in the grouped work list. Charge all
   extra bytes and time spent building it. Keep full key and pack
   checks, canonical output order and every alternative location.
   Judge the **whole** batch against fused B with A as the baseline.
2. To isolate pack count, repack the same logical keys into different
   numbers of packs while holding the exact query stream, misses and
   returned row count fixed. Verify the new physical coordinates for
   each layout. Interleave layouts and report the spread of paired ratios.
3. Revisit cache policy and prefix directories separately for cold
   or partially resident queries. These warm results cannot select an
   on-disk segment format or a production dispatcher.
