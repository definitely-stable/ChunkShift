# REPO-INDEX-005 · Adjacent frame ordinals and output positions

**REPO-INDEX-005/EVIDENCE-20261230-005** · Refs #145, #148 · RUNNING

**Keep direct A as the baseline and position-only B as the indirect
control.** In runs 007 and 008, carrying the frame ordinal in the grouped work list reduced
median paired full-batch time by 6.2% in the first run and 8.2% in
the repeat. It added four bytes per reserved location. Only one of
29 workloads cleared the same directional screen twice. Neither run
met the [criterion for replacing the list](../../../tools/repository-pack-lab/V1-ORDINALS.md).
The compact follow-up (009) removed the extra list bytes and still
had two losses. Production selection stays deferred. Fixed24, the segment columns,
persisted identities and production code are unchanged.

## Why this test

The [stage study](REPO-INDEX-005-EVIDENCE-20261230-004.md) identified
verified frame lookup as a candidate for optimization. Here both B
loops write straight to the output. B0 groups Int32 result positions.
B1 fills (Int32 frame ordinal, Int32 result position) during the same
grouping pass. It reads the ordinal from that list during resolution.
Both recover the original match, verify the full object key and pack
identity and retain all alternate locations in order. There is no
per-pack staging buffer. Each probe owns just one work list.

## Time

The first table uses **median per-block time changes** for B1 relative
to B0. Each run has 174 paired observations across 29 workloads. Negative
values mean B1 spent less time. Compute `100 × (B1 / B0 − 1)` within
each pair. Subtract search from total before calculating post-search
ratios. Phase medians do not add.

| Stage | 007 | 008 |
|---|---:|---:|
| Unchanged search | +2.8% | −1.9% |
| Grouping, including new ordinal loads | +49.0% | +44.9% |
| Resolution including verified output | −15.9% | −15.0% |
| All work after search | −11.9% | −12.1% |
| Full batch | **−6.2%** | **−8.2%** |

Grouping was small to begin with. Its marginal median went from 0.54
to 0.86 ms in 007 and from 0.50 to 0.81 ms in 008. Resolution went
from 23.72 to 20.24 ms and from 18.73 to 15.88 ms respectively.
The change moves ordinal reads into grouping. These timings cannot
establish a specific cache-miss mechanism.

In the following tables **B0/B1 above one favors B1**. Each ratio is
a median of paired times. Taking the ratio of displayed medians or
inverting a median can give a different result. The original cases
cover eight shapes at both sizes on 1M keys. Narrow cases select fewer
packs on that segment. Mixed cases use 57,600 keys in 128 packs with
real Raw and zstd copies. Faster pairs count individual calls. W/L/?
counts workloads passing the screen for B1, passing in reverse or
remaining unresolved.

| Family | Run | Search | Group | Resolve | Post | Total | Faster pairs | W/L/? |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| original | 007 | 1.024 | 0.664 | 1.233 | 1.207 | 1.118 | 63/96 | 4/0/12 |
| original | 008 | 1.033 | 0.645 | 1.167 | 1.133 | 1.109 | 62/96 | 5/0/11 |
| narrow | 007 | 0.885 | 0.690 | 1.106 | 1.024 | 0.934 | 20/48 | 0/1/7 |
| narrow | 008 | 1.005 | 0.812 | 1.205 | 1.140 | 1.059 | 30/48 | 2/0/6 |
| mixed | 007 | 0.949 | 0.642 | 1.108 | 1.101 | 1.053 | 16/30 | 0/0/5 |
| mixed | 008 | 1.013 | 0.719 | 1.153 | 1.153 | 1.199 | 17/30 | 1/0/4 |
| all | 007 | 0.973 | 0.671 | 1.189 | 1.134 | 1.066 | 99/174 | 4/1/24 |
| all | 008 | 1.019 | 0.690 | 1.176 | 1.137 | 1.090 | 109/174 | 8/0/21 |

B1 on the original workloads reduced full time by 10.6% and 9.8%
respectively. On narrower selections the sign changed from +7.1% to
−5.6%. Search alone moved by +13.0% in the first narrow run despite
identical search logic. The short trials on a shared host do not support
a cutoff by pack count. Relative to direct A, median paired B1/A time
was 1.91× in 007 and 2.00× in 008. B1/A exceeded one in all 29
per-workload medians in both runs.

## Memory

Constructor allocations in bytes include the B probe and its owned
arrays. List columns show just the array bodies. The numbers were
identical in both runs. The shared input, resident segment and cache
are outside these allocations.

| Profile | Q | Capacity | B0 list | B1 list | B0 constructor | B1 constructor | Extra |
|---|---:|---:|---:|---:|---:|---:|---:|
| ceiling | 32,000 | 32,000 | 128,000 | 256,000 | 3,716,280 | 3,844,280 | 128,000 |
| ceiling | 48,000 | 48,000 | 192,000 | 384,000 | 5,572,280 | 5,764,280 | 192,000 |
| mixed | 32,000 | 38,400 | 153,600 | 307,200 | 4,455,096 | 4,608,696 | 153,600 |
| mixed | 48,000 | 54,400 | 217,600 | 435,200 | 6,311,096 | 6,528,696 | 217,600 |

The list doubles in size. The complete B workspace grows by about 3.45%
because both modes also reserve 104 bytes per output, 8 bytes per match
and 4 bytes per pack counter. Both mixed sizes reserve space for 6,400
possible additional locations. Count reserved slots even on a miss.

The per-thread managed allocation counter around warm calls recorded
0 B in A, 104 B in every B1 call and 104 B in 347 of 348 B0 calls.
One B0 call recorded 4,656 B in run 008 (ceiling, middle, 48,000,
third block). The observation is included. Its cause is unknown.
The three probes coexist in each worker. The constructor difference
measures incremental managed allocation for one resolver. Peak process
RSS cannot be separated by mode in this design.

## Stability and full results

The screen requires a median speedup ≥1.10 and at least five wins in
six blocks on **total** time. Apply the same rule with B0 and B1
exchanged for a loss. Each comparison reports the B0/B1 ratio, number
of faster B1 calls and result (+/−/?). Times are median milliseconds for
**A / B0 / B1**. The second run used fresh processes and identical DLLs.

| Family | Q | Shape or packs | 007 ms | 007 comparison | 008 ms | 008 comparison |
|---|---:|---|---:|---:|---:|---:|
| original | 32,000 | head | 13.49/25.63/23.16 | 1.159 · 4/6 ? | 12.21/28.09/31.59 | 0.813 · 2/6 ? |
| original | 32,000 | middle | 11.93/28.86/21.83 | 1.171 · 4/6 ? | 11.73/24.99/23.31 | 1.300 · 4/6 ? |
| original | 32,000 | high | 15.17/26.60/27.12 | 0.948 · 2/6 ? | 13.14/27.71/24.09 | 1.086 · 3/6 ? |
| original | 32,000 | edges | 13.23/27.17/30.29 | 0.977 · 3/6 ? | 11.09/24.46/24.09 | 0.999 · 3/6 ? |
| original | 32,000 | eight | 15.79/38.77/29.11 | 1.287 · 5/6 + | 10.80/27.99/26.23 | 0.918 · 2/6 ? |
| original | 32,000 | stripes | 16.42/42.68/33.25 | 1.618 · 5/6 + | 14.58/30.37/28.22 | 1.119 · 5/6 + |
| original | 32,000 | islands | 14.53/37.93/36.72 | 1.043 · 4/6 ? | 14.65/33.77/29.31 | 1.158 · 3/6 ? |
| original | 32,000 | spread | 40.90/57.69/41.01 | 1.138 · 5/6 + | 42.43/62.39/53.71 | 1.283 · 4/6 ? |
| original | 48,000 | head | 12.11/36.31/39.95 | 0.995 · 3/6 ? | 10.90/28.39/24.34 | 1.106 · 5/6 + |
| original | 48,000 | middle | 17.21/32.41/36.71 | 1.126 · 4/6 ? | 10.16/26.62/23.07 | 1.147 · 4/6 ? |
| original | 48,000 | high | 14.97/44.60/41.48 | 1.386 · 4/6 ? | 11.50/30.12/26.70 | 1.080 · 4/6 ? |
| original | 48,000 | edges | 13.81/48.67/32.37 | 1.196 · 3/6 ? | 10.32/25.86/27.91 | 1.009 · 3/6 ? |
| original | 48,000 | eight | 11.44/43.71/40.00 | 1.004 · 3/6 ? | 10.96/31.31/25.49 | 1.180 · 5/6 + |
| original | 48,000 | stripes | 13.39/50.81/36.11 | 1.411 · 6/6 + | 10.37/27.84/26.89 | 1.157 · 4/6 ? |
| original | 48,000 | islands | 15.11/46.17/36.52 | 1.205 · 4/6 ? | 10.41/34.04/24.78 | 1.252 · 6/6 + |
| original | 48,000 | spread | 36.07/57.22/47.95 | 1.094 · 4/6 ? | 31.99/49.69/43.95 | 1.163 · 5/6 + |
| narrow | 32,000 | 64 | 33.11/35.64/42.09 | 0.847 · 2/6 ? | 35.42/29.68/33.79 | 1.093 · 4/6 ? |
| narrow | 32,000 | 128 | 42.05/57.94/50.29 | 1.126 · 4/6 ? | 30.28/41.41/38.87 | 1.075 · 4/6 ? |
| narrow | 32,000 | 256 | 33.75/54.12/50.40 | 1.018 · 3/6 ? | 29.06/40.51/43.31 | 0.966 · 3/6 ? |
| narrow | 32,000 | 512 | 38.27/48.04/45.68 | 1.233 · 4/6 ? | 32.44/58.97/49.69 | 1.170 · 4/6 ? |
| narrow | 48,000 | 64 | 57.57/46.51/60.57 | 0.747 · 2/6 ? | 27.13/43.91/42.36 | 1.002 · 3/6 ? |
| narrow | 48,000 | 128 | 40.71/53.76/65.42 | 0.822 · 1/6 - | 28.17/39.39/40.27 | 0.968 · 2/6 ? |
| narrow | 48,000 | 256 | 34.68/62.33/56.65 | 1.081 · 3/6 ? | 27.47/44.19/37.25 | 1.132 · 5/6 + |
| narrow | 48,000 | 512 | 30.57/55.49/63.44 | 0.924 · 1/6 ? | 28.97/52.67/43.85 | 1.112 · 5/6 + |
| mixed | 32,000 | 80 | 5.32/22.14/16.23 | 1.548 · 4/6 ? | 3.47/11.88/11.05 | 1.189 · 4/6 ? |
| mixed | 32,000 | 96 | 6.85/18.55/20.28 | 1.159 · 4/6 ? | 3.79/11.17/12.18 | 0.977 · 2/6 ? |
| mixed | 32,000 | 128 | 4.95/15.57/15.57 | 1.079 · 3/6 ? | 5.09/14.24/7.54 | 1.856 · 5/6 + |
| mixed | 48,000 | 112 | 7.23/23.15/20.88 | 0.963 · 2/6 ? | 4.12/11.49/13.98 | 0.970 · 3/6 ? |
| mixed | 48,000 | 128 | 5.75/23.76/23.22 | 0.988 · 3/6 ? | 4.83/15.19/14.85 | 1.176 · 3/6 ? |

Only **32,000 stripes** passed twice. The measured speedup varied from
1.618× to 1.119×. The initial loss at 48,000 with 128 packs in the
large index did not clear the reverse screen again. The direction of
the median changed in 10 of 29 cases between runs.

An exploratory split by which B ran first gave 49/87 versus 50/87
faster B1 calls in 007, then 53/87 versus 56/87 in 008 (B0 first,
then B1 first). Only three pairs per order are available within each
workload. In 14 cases in 007 and nine cases in 008 the sign of the
median differed between these two subsets. All observations are
retained. The screen does not imply statistical significance.

## Evidence and validation

- [007](data/REPO-INDEX-005-20261230-007/results.json) was recorded
  at `7560f92f11e832d09b14090150992771308d1c7b` and
  [008](data/REPO-INDEX-005-20261230-008/results.json) at
  `5d17951a18311c00408a479642f59721af38f860`. Linux x64, AMD EPYC
  9V74, .NET 10.0.8 Release JIT with tiering off, Python 3.14.10.
  The original build embeds its pre-commit revision `30519ac`.
  Five DLL hashes, the scale file and probe sizes matched across runs.
- Each run replayed the independent Python projections and per-pack
  histograms from 005 and 006. Rebuilt physical projections, answers
  and cache states matched. Each had 522 timed calls and 87 warmups,
  with 256,256 and 7,616 cache hits in the two profiles including warmup.
  No additional opens or evictions followed priming. Resident index
  charge was 64,172,032 and 4,117,504 bytes within the 64 MiB limit.
- Untimed controls exercised sparse grouping with both layouts, a
  duplicate placed at physical ordinals 0 and 2 in different packs,
  sparse copies with a miss and the 108 Gap32 dictionary cases per
  worker. The same Core and Repository DLLs passed 95 focused Pack
  tests. All 44 golden vectors verified. The full solution, NativeAOT,
  cold cache, payload I/O and billion-key scale remain outside these
  short measurements.

Reproduce the checks without rerunning the benchmark.

```bash
lab=tools/repository-pack-lab
base=docs/research/results/data/REPO-INDEX-005-20261230
python3.14 -B "$lab/v1_ordinals.py" "$base-007" --audit
python3.14 -B "$lab/v1_ordinals.py" "$base-008" --audit --repeat-of "$base-007"
python3.14 -B "$lab/v1_ordinals.py" "$base-009" --audit
python3.14 -B -m unittest discover -s "$lab" -p 'test_*.py'
```

## Follow-up with a four-byte pair

[Run 009](data/REPO-INDEX-005-20261230-009/results.json) was collected at
`603e7eb09b075ae92e0499d7556cb7ad11b4d6ce`. It repeated the 29 cases with
a compact B2 in place of B1. The high 16 bits hold the frame ordinal
and the low 16 hold the result position. The signed Int32 is only an
in-memory carrier. The packed value is never compared as a sort key.
All bit patterns are valid. Both conversions are checked. If capacity
including copies or the frame count of any pack exceeds 65,536, the
probe selects B0 before grouping. Every measured case used compact
pairs. These results compare B2 against B0 within run 009. No B1/B2
head-to-head was timed.

| Family | Search | Group | Resolve | Post | Total | Faster pairs | W/L/? |
|---|---:|---:|---:|---:|---:|---:|---:|
| original | 0.959 | 0.794 | 1.125 | 1.118 | 1.070 | 58/96 | 3/0/13 |
| narrow | 0.992 | 0.720 | 1.005 | 0.977 | 0.960 | 22/48 | 2/2/4 |
| mixed | 1.056 | 0.888 | 1.188 | 1.156 | 1.059 | 19/30 | 2/0/3 |
| all | 0.968 | 0.788 | 1.108 | 1.093 | 1.052 | 99/174 | 7/2/20 |

B0/B2 ratios use the same paired rule. The median full-time change was
**−4.93%**, with grouping +26.98% and resolution −9.78%. B2 lost at
32k with 512 touched packs (0.793×, 0/6 faster) and 48k with 64 packs
(0.837×, 1/6 faster). The other 20 unresolved cases show no reliable
advantage in this screen. Median B2/A was 2.071×. Direct A won the
per-workload medians against B2 in all 29 cases. Individual B0/B2
ratios ranged from 0.077 to 10.109 on the shared machine. This short
single-run comparison does not justify replacing B0.

| Profile | Q | Capacity | B0 list | B2 list | B0 constructor | B2 constructor | Extra |
|---|---:|---:|---:|---:|---:|---:|---:|
| ceiling | 32,000 | 32,000 | 128,000 | 128,000 | 3,716,288 | 3,716,288 | 0 |
| ceiling | 48,000 | 48,000 | 192,000 | 192,000 | 5,572,288 | 5,572,288 | 0 |
| mixed | 32,000 | 38,400 | 153,600 | 153,600 | 4,455,104 | 4,455,104 | 0 |
| mixed | 48,000 | 54,400 | 217,600 | 217,600 | 6,311,104 | 6,311,104 | 0 |

There was **zero incremental allocation** for B2 relative to B0 in
this build. Each B probe was eight bytes larger than the corresponding
position-only probe in the earlier build after adding compact-mode
state. Warm calls allocated 104 B in either B mode and zero in A.

The new worker also checked signed high bits, rejected out-of-domain
indices, verified both count limits, and resolved real all-hit batches
of 65,536 and 65,537 keys against A. The latter took the fallback.
The sparse and dense alternate-copy checks passed. The same 95 focused
Pack tests and 44 vectors passed with these DLLs, along with a replay
of the older mixed and BLAKE3 controls.

## Next comparison

1. Hold the logical keys and exact queries fixed across alternate pack
   layouts to isolate locality. Start with the two narrow regressions
   and the 32k stripes result. Keep full-key and per-pack checks.
2. Compare B0, B1 and B2 in the same balanced blocks with A as the
   reference. Require repeatable wins before considering any dispatch
   policy. Keep the four-byte guard independent of persisted formats.
