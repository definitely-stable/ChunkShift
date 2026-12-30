# REPO-INDEX-005 · Same keys, four resolvers and two cache budgets

**REPO-INDEX-005/EVIDENCE-20261230-006** · #145, #148 · **DEFER** production selection

Keep direct A as the baseline and position-only B0 as the indirect
control. Direct A won all 45 warm comparisons on the fixed-key series.
The four-byte pair B2 cut median paired time by 10.77% against B0,
but only four of 15 workloads cleared the screen. The eight-byte pair
B1 won two and lost one. Neither met the replacement rule.

When only half the indexes fit, visiting resident packs first cut the
number of opens in half. With B0 it was faster in 23 of 24 pairs.
Use that order as the preferred **lab comparison for B0 on repeated
full sweeps**. Retain the ascending control. The scheduling screen
across all three B variants failed for B2. There is no new default,
production dispatch rule or change to Fixed24.

## Question and decision rule

Do grouped ordinals help when the query set stays fixed across changes
in pack count? Does the answer change when index admission causes
evictions? Separately, do the signals from
[007–009](REPO-INDEX-005-EVIDENCE-20261230-005.md) recur on the original
1M-key segment?

All four modes use Gap32 with sorted distinct queries and verify the
same ordered physical answers. A takes coordinates from the segment.
B0 groups Int32 result positions and reads the frame ordinal by row
during resolution. B1 groups two Int32 values, B2 two UInt16 values.
B2 requires both output capacity and every pack's frame count to fit
65,536. Outside that domain it falls back to B0.

The [fixed-key protocol](../../../tools/repository-pack-lab/V1-LAYOUTS.md)
specifies one warmup, eight balanced four-mode blocks, full-time
ratios and a directional screen. A win (+) requires median speedup
≥1.10 and ≥7 of 8 faster calls. Apply the same rule in reverse for
a loss (−). Other results are unresolved (?). Replacement requires
a majority of wins in **each** family with zero losses. Scheduling
requires fewer opens and bytes in all nine comparisons, a majority of
time wins for each B and zero losses. The
[1M replay](../../../tools/repository-pack-lab/V1-REPLAY.md) checks
recurrence on three selected workloads separately.

## Included runs

| RunId and data | Measured commit | Timed / warmup | Timed seconds / driver seconds |
|---|---|---:|---:|
| [REPO-INDEX-005/RUN-20261230-010-49e54e0-linux-x64](data/REPO-INDEX-005-20261230-010/results.json) | `49e54e02eba8b30fb21d62a70c57b5f1b9dee22d` | 672 / 84 | 29.20 / 95.95 |
| [REPO-INDEX-005/RUN-20261230-011-24351b0-linux-x64](data/REPO-INDEX-005-20261230-011/results.json) | `24351b0b0d12c27551b21bde1685424f5cd2db7f` | 96 / 12 | 3.90 / 24.84 |

Clean Linux x64 checkouts, AMD EPYC 9V74, four CPUs of quota, 32 GiB
memory limit, .NET SDK 10.0.204, runtime 10.0.8 Release JIT with tiering
disabled, Python 3.14.10. Each raw file records its command, clock,
inputs, per-file and binary fingerprints, host, counters and samples.
Definition digests are
`26f3594220189021c4607331d44c0ddf66be1151bda9d87f8aa16ba9fade97e8`
and `144a5a1da08ed9d1e06197daea26467e0603eae4b71b1f62d27ad8f75665a0fd`.
Driver time includes preparation, rebuild and checks. No retained
observations were discarded. One preliminary 64-pack integration check
was outside the timed study. The two runs are never pooled.

## Fixed keys, run 010

The same 131,072 Raw objects were physically repartitioned across
64–1,024 equal-sized packs. Independent Python decoding verified all
655,360 frames in 1,984 files, including content, identity, ordinal
and encoding. Every repartition had the same sorted queries and hit
flags per workload. The 32k sets have 24,000 hits, 48k has 36,000.
All packs contribute. The three logical digests stay constant while
the per-layout physical output digests change. Each call matched the
full ordered oracle and every pack group boundary.

Times in this record are marginal medians in milliseconds. Each
comparison column gives the median of within-block **left / right**
times, faster calls for the right side, and the screen. Dividing the
displayed marginal medians can give a different value. Ratios above
one favor the right side. The offline audit prints the ranges.

| Packs | Workload | A | B0 | B1 | B2 | B0/B1 | B0/B2 | B1/B2 |
|---:|---|---:|---:|---:|---:|---|---|---|
| 64 | spread32 | 7.193 | 20.959 | 20.580 | 18.972 | 1.064 5/8 ? | 1.481 5/8 ? | 1.383 5/8 ? |
| 64 | stripes32 | 2.129 | 13.473 | 13.460 | 13.729 | 0.924 3/8 ? | 0.954 1/8 ? | 1.036 4/8 ? |
| 64 | spread48 | 6.948 | 24.707 | 28.543 | 24.118 | 0.996 4/8 ? | 1.097 5/8 ? | 1.198 6/8 ? |
| 128 | spread32 | 4.716 | 20.407 | 16.153 | 15.448 | 1.015 5/8 ? | 1.150 5/8 ? | 1.073 5/8 ? |
| 128 | stripes32 | 2.590 | 21.195 | 13.846 | 14.461 | 1.536 7/8 + | 1.209 8/8 + | 0.832 3/8 ? |
| 128 | spread48 | 6.993 | 30.681 | 19.751 | 23.333 | 1.684 7/8 + | 1.239 7/8 + | 0.877 3/8 ? |
| 256 | spread32 | 6.014 | 16.111 | 15.132 | 12.622 | 1.119 6/8 ? | 1.236 7/8 + | 1.152 7/8 + |
| 256 | stripes32 | 2.835 | 12.898 | 18.654 | 11.282 | 0.816 1/8 - | 1.059 4/8 ? | 1.669 7/8 + |
| 256 | spread48 | 7.818 | 33.641 | 38.173 | 25.337 | 0.799 3/8 ? | 1.488 5/8 ? | 1.467 7/8 + |
| 512 | spread32 | 9.414 | 32.160 | 22.887 | 30.217 | 1.534 6/8 ? | 1.250 6/8 ? | 0.849 3/8 ? |
| 512 | stripes32 | 3.113 | 13.269 | 12.955 | 13.584 | 0.997 4/8 ? | 0.997 4/8 ? | 0.965 2/8 ? |
| 512 | spread48 | 10.378 | 42.534 | 33.990 | 38.135 | 1.115 6/8 ? | 1.036 4/8 ? | 0.823 1/8 - |
| 1,024 | spread32 | 6.485 | 20.482 | 19.526 | 16.983 | 1.125 6/8 ? | 1.167 7/8 + | 1.048 5/8 ? |
| 1,024 | stripes32 | 4.045 | 19.837 | 16.724 | 17.692 | 1.148 5/8 ? | 1.263 6/8 ? | 1.039 4/8 ? |
| 1,024 | spread48 | 7.034 | 24.356 | 24.345 | 22.853 | 1.130 5/8 ? | 1.175 4/8 ? | 1.065 5/8 ? |

Median paired B0/A, B1/A and B2/A were 3.863, 3.693 and 3.432.
A was faster in 119, 118 and 119 of 120 pairs respectively. Grouping
cost increased 44.26% for B1 and 10.67% for B2 relative to B0.
Resolution with output fell 9.86% and 12.67%. All percentages are
medians of per-pair time changes. Stage medians do not add.

The number of hits per pack fell as expected. For spread32 the
range went from 356–394 at P=64 to 11–32 at P=1,024. Full time was
non-monotone. For example B0 rose from 16.11 ms at P=256 to 32.16
at P=512, then fell to 20.48 at P=1,024. Changing P also changes
per-pack overhead and the order of the physical groups. A fresh
worker per P leaves machine variability in that comparison. These
data do not support a switch based on pack count.

## Half-budget repeat, run 010

The initial half occupies the same bytes under either policy. Each
resolver owns its cache. After warmup, the upper half is resident.
In the next ascending sweep, admitting the lower half displaces the
upper half before use. This pattern repeats. Resident-first consumes
all cached groups before admitting the others, so the cached half
alternates. Python replay agreed on all counters, peaks and LRU
intervals. Each trial still returns results in query order.

| Packs | Workload | Order | A | B0 | B1 | B2 | B0/B1 | B0/B2 | B1/B2 |
|---:|---|---|---:|---:|---:|---:|---|---|---|
| 64 | spread48 | lru | 7.342 | 110.787 | 105.115 | 89.445 | 1.043 5/8 ? | 1.147 5/8 ? | 1.144 5/8 ? |
| 64 | spread48 | resident | 6.796 | 59.771 | 65.442 | 46.031 | 0.959 3/8 ? | 1.077 4/8 ? | 1.135 5/8 ? |
| 512 | spread32 | lru | 11.117 | 180.243 | 190.470 | 158.973 | 0.960 3/8 ? | 1.011 4/8 ? | 1.097 6/8 ? |
| 512 | spread32 | resident | 6.323 | 92.486 | 100.445 | 103.347 | 0.959 3/8 ? | 0.838 3/8 ? | 0.959 4/8 ? |
| 1,024 | stripes32 | lru | 3.348 | 223.586 | 180.272 | 210.203 | 1.282 7/8 + | 1.190 4/8 ? | 0.952 4/8 ? |
| 1,024 | stripes32 | resident | 3.604 | 90.520 | 114.998 | 100.752 | 0.816 2/8 ? | 1.005 4/8 ? | 1.189 6/8 ? |

For each B, moving from ascending LRU to resident-first reduced
additional opens and evictions from 12,800 to 6,400, and logical
metadata bytes from 190,894,080 to 95,447,040 over 24 measured calls.
Across the three B variants that is **38,400 → 19,200 opens**,
**572,682,240 → 286,341,120 bytes**, and 0 → 19,200 hits. These count
cache accesses per pack group. Priming and warmup are excluded.

The following ratios pair the same B under ascending and resident-first
by block. Upper and lower give the medians when the resident-first
trace begins with the upper or lower half. Ascending always starts
with the upper half. The final columns are median process-wide managed
allocations per asynchronous call in MiB, including runtime activity.

| Packs | Workload | Mode | LRU/resident [range] | Faster | Upper | Lower | LRU MiB | Resident MiB |
|---:|---|---|---|---|---:|---:|---:|---:|
| 64 | spread48 | B0 | 1.937 [1.186, 2.514] | 8/8 + | 1.966 | 1.692 | 8.12 | 4.06 |
| 64 | spread48 | B1 | 1.659 [1.040, 4.508] | 8/8 + | 1.626 | 1.659 | 8.13 | 4.06 |
| 64 | spread48 | B2 | 1.642 [0.883, 2.661] | 6/8 ? | 1.353 | 1.886 | 8.13 | 4.06 |
| 512 | spread32 | B0 | 1.562 [0.711, 2.849] | 7/8 + | 1.767 | 1.562 | 9.01 | 4.51 |
| 512 | spread32 | B1 | 2.126 [0.378, 3.063] | 7/8 + | 2.153 | 1.690 | 9.01 | 4.51 |
| 512 | spread32 | B2 | 1.817 [0.646, 2.508] | 6/8 ? | 1.740 | 2.091 | 9.01 | 4.51 |
| 1,024 | stripes32 | B0 | 2.407 [1.218, 3.491] | 8/8 + | 2.366 | 2.699 | 10.01 | 5.01 |
| 1,024 | stripes32 | B1 | 1.564 [0.518, 2.999] | 7/8 + | 1.564 | 1.751 | 10.02 | 5.01 |
| 1,024 | stripes32 | B2 | 2.084 [1.606, 3.858] | 8/8 + | 1.795 | 2.339 | 10.02 | 5.01 |

Resident-first was faster in 65/72 pairs. B0 improved in 23/24
(median time change −49.13%), B1 in 22/24 (−40.49%) and B2 in 20/24
(−46.67%). Only one of the three B2 cells passed. This result is
specific to repeated full sweeps with uniform pack sizes. The three
partial controls use different queries and cannot isolate a P trend.

## Replacement screen, run 010

For each pair the four columns give median ratio, median change of
right-side time, faster pairs and counts of wins/losses/unresolved
workloads. Warm combines the first three families descriptively.
Neither pair width meets the per-family requirement.

| Family | B0/B1 | Δ B1 | Faster | W/L/? | B0/B2 | Δ B2 | Faster | W/L/? | B1/B2 | Δ B2 | Faster | W/L/? |
|---|---:|---:|---:|---|---:|---:|---:|---|---:|---:|---:|---|
| spread32 | 1.096 | -8.76% | 28/40 | 0/0/5 | 1.201 | -16.71% | 30/40 | 2/0/3 | 1.068 | -6.40% | 25/40 | 1/0/4 |
| stripes32 | 0.998 | +0.20% | 20/40 | 1/1/3 | 1.039 | -3.72% | 23/40 | 1/0/4 | 0.998 | +0.30% | 20/40 | 1/0/4 |
| spread48 | 1.091 | -8.34% | 25/40 | 1/0/4 | 1.108 | -9.72% | 25/40 | 1/0/4 | 1.040 | -3.85% | 22/40 | 1/1/3 |
| lru | 1.061 | -5.71% | 15/24 | 1/0/2 | 1.049 | -4.57% | 13/24 | 0/0/3 | 1.093 | -8.42% | 15/24 | 0/0/3 |
| resident | 0.939 | +6.51% | 8/24 | 0/0/3 | 0.935 | +6.91% | 11/24 | 0/0/3 | 1.111 | -9.94% | 15/24 | 0/0/3 |
| warm | 1.068 | -6.32% | 73/120 | 2/1/12 | 1.121 | -10.77% | 78/120 | 4/0/11 | 1.048 | -4.62% | 67/120 | 3/1/11 |

## Original 1M replay, run 011

Each result, including every miss and every location, matched the
[005 projection](data/REPO-INDEX-005-20261230-005/results.json).
The worker primed all 1,024 pack indexes for each B. The table shows
**touched** packs. No additional opens or evictions occurred.

| Touched | Workload | A | B0 | B1 | B2 | B0/B1 | B0/B2 | B1/B2 |
|---:|---|---:|---:|---:|---:|---|---|---|
| 1,024 | stripes | 12.959 | 27.196 | 20.021 | 21.409 | 1.276 8/8 + | 1.247 5/8 ? | 0.899 2/8 ? |
| 512 | p512 | 29.087 | 35.875 | 34.151 | 34.120 | 1.111 5/8 ? | 1.013 4/8 ? | 1.050 5/8 ? |
| 64 | p64 | 48.564 | 63.774 | 52.662 | 77.124 | 1.207 5/8 ? | 0.960 3/8 ? | 0.755 2/8 ? |

- The B1 advantage at 32k stripes recurred, 1.276× [1.036, 2.652]
  in 8/8 pairs. A still had the lowest median time.
- The B2 loss at 32k P512 changed direction, 1.013× [0.819, 1.697]
  in 4/8 pairs. At 48k P64 the direction persisted, 0.960×
  [0.333, 1.500] in 3/8. Neither met the loss criterion. This does
  not establish equivalence.
- Across these selected cases the paired B0/A, B1/A and B2/A medians
  were 1.444, 1.259 and 1.484. A had lower marginal medians in all
  nine comparisons, but only two passed the directional screen.

## Memory and limits

The segment has 32N key bytes, 8N reference bytes and 88P bytes
of pack descriptors. A uses 24N extra coordinate bytes. At N=131,072
these cost 3,145,728 bytes. B needs a separate PackIndex cache. Its
full charge is 8,399,360–8,560,640 bytes, the half-budget controls
use 4,199,680, 4,237,312 or 4,280,320 bytes. At 1M, A coordinates
cost 24,000,000 bytes and one fully primed B cache costs 64,172,032
bytes. Keeping all touched indexes here costs more than the saved
column. Other readers could share those indexes in a different design.

| Q | B0 list | B1 list | B2 list | B0/B2 probe allocation | B1 extra |
|---:|---:|---:|---:|---:|---:|
| 32,000 | 128,000 | 256,000 | 128,000 | 3,712,448–3,716,288 | 128,000 |
| 48,000 | 192,000 | 384,000 | 192,000 | 5,568,448–5,572,288 | 192,000 |

Each probe includes 8Q match bytes, 104Q output bytes and 4P group
bytes. The general A probe reserves an unused B0 list and groups.
B2's constructor matched B0 exactly. The resident-first policy adds
one reusable 4P-byte pending array per serial trace outside the probe.
Every timed synchronous B call allocated 104 bytes. A allocated zero
bytes in 010. In 011 a single P512 A call recorded 40 bytes, the rest
zero. These are current-thread counters for synchronous calls only.

Charges exclude stream objects, array headers, other managed objects
and OS cache. All modes share the process, GC and local filesystem.
Up to 3,072 sources can be open at once because independent caches
coexist. Neither the per-resolver accounting nor the allocation
counters estimate process RSS or persisted bytes per key.

## Verification and scope

The two measured builds each passed 95 focused Pack tests against the
same library binaries as their worker, 44 golden vectors and legacy
BLAKE3 and mixed-copy controls. The new offline tests check order,
unmodified inputs, per-call counters, workspace sizes, original
reference, LRU history and decision arithmetic. The short experiments
do not qualify NativeAOT, cold storage, network reads, production
budgets or billion-key scale. Full-key checks remain mandatory.

Use the protocol links above to rerun. To audit the retained data
without .NET, pack generation or new timings, from the repository root
with Python 3.14 run

```bash
lab=tools/repository-pack-lab
base=docs/research/results/data/REPO-INDEX-005-20261230
python3.14 -B "$lab/v1_layouts.py" "$base-010" --audit
python3.14 -B "$lab/v1_replay.py" "$base-011" --audit
python3.14 -B -m unittest discover -s "$lab" -p 'test_*.py'
```
