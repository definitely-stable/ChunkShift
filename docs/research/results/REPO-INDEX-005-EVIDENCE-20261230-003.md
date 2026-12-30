# REPO-INDEX-005 · Dense batches across byte prefixes

**REPO-INDEX-005/EVIDENCE-20261230-003** · Refs #145, #148 · RUNNING

**Keep Gap32 as a dense lab comparator. DEFER production selection.**
Neither a merge starting at a single lower bound (LB) nor a first-byte
directory (F8) cleared the [paired screen](../../../tools/repository-pack-lab/V1-FANOUT.md)
against Gap32 in any of the 16 workloads. The comparison does not
promote Gap32 over the [previous 1:32 control](REPO-INDEX-005-EVIDENCE-20261230-002.md).
That control was outside this run. Direct A stays the addressing
baseline. Fixed24, physical identities and all production code stay
unchanged.

## Findings

- For one continuous quarter of the sorted index, none of the three
  plans established a two-mode advantage. Starting in the middle or at
  the high end no longer forces a scan from key zero in any of them.
- With separated ranges a single initial seek leaves long internal
  gaps. F8 beats LB on five of the six cases with two, eight or 32
  bands. For eight bands and 32k requests the paired speedups are
  **2.43× A and 1.63× B**. Gap32 already skips these gaps.
- The islands workload selects just the middle quarter **within every
  byte prefix**. F8 still starts at each bucket's first key. Gap32
  beats F8 at both sizes, reaching **2.01× A and 1.45× B** at 48k.
  These ratios use paired F8/Gap32 times in that direction.
- The directory holds 256 cumulative row counts (1,024 bytes). Each
  build allocated 1,048 managed bytes here. Six warm builds took
  23.6–98.1 µs, median 46.75 µs. The table is built only by the lab
  experiment. A short build and small footprint alone give no reason
  to add it to the segment format.

### Total time

Every numeric pair is **direct A / warm indirect B**. Times are median
milliseconds per full batch. Ratios are medians of six *paired* times
of control divided by candidate. A `+` requires ≥1.10× and five wins in
six blocks in **each** mode. A `-` means the same test cleared in the
reverse direction. A `?` is unresolved. Neither reciprocating a median
nor dividing two median times generally reproduces the paired statistic.

| Shape | Q | Gap32 ms | LB ms | F8 ms | Gap32/LB | Gap32/F8 | LB/F8 |
|---|---:|---:|---:|---:|---:|---:|---:|
| head | 32,000 | 11.19/28.57 | 11.45/35.82 | 12.79/34.22 | 0.93/0.79 ? | 0.91/0.79 ? | 0.83/0.97 ? |
| head | 48,000 | 13.03/45.58 | 10.58/44.28 | 11.95/43.34 | 1.15/1.02 ? | 1.08/1.11 ? | 0.87/1.08 ? |
| middle | 32,000 | 16.22/23.62 | 15.08/23.33 | 12.36/26.61 | 1.15/1.00 ? | 1.26/0.90 ? | 1.04/0.93 ? |
| middle | 48,000 | 17.07/45.51 | 25.89/65.13 | 15.69/57.05 | 0.90/0.58 ? | 1.19/0.84 ? | 1.38/1.10 ? |
| high | 32,000 | 11.20/19.75 | 10.97/27.06 | 11.94/22.72 | 1.03/0.69 ? | 0.89/0.83 ? | 0.97/1.16 ? |
| high | 48,000 | 14.11/42.29 | 12.78/46.61 | 12.86/41.31 | 0.87/0.81 ? | 1.08/0.94 ? | 1.03/1.13 ? |
| edges | 32,000 | 8.94/22.52 | 30.45/35.51 | 12.50/27.77 | 0.35/0.62 - | 0.75/0.82 ? | 2.39/1.34 + |
| edges | 48,000 | 10.64/43.40 | 27.56/58.44 | 9.96/98.14 | 0.42/0.73 ? | 1.21/0.56 ? | 2.89/0.63 ? |
| eight | 32,000 | 10.03/21.87 | 21.71/39.70 | 9.38/25.42 | 0.47/0.49 - | 1.03/0.88 ? | 2.43/1.63 + |
| eight | 48,000 | 11.96/47.04 | 30.57/86.86 | 15.19/44.35 | 0.45/0.63 - | 0.81/1.07 ? | 1.84/1.79 + |
| stripes | 32,000 | 10.01/21.57 | 25.18/35.46 | 10.95/23.55 | 0.43/0.62 - | 1.06/1.01 ? | 2.50/1.37 + |
| stripes | 48,000 | 12.01/50.17 | 29.41/69.99 | 12.86/35.84 | 0.40/0.72 ? | 0.95/1.23 ? | 2.42/1.53 + |
| islands | 32,000 | 15.54/27.70 | 29.67/41.21 | 25.43/35.54 | 0.54/0.70 - | 0.64/0.78 - | 1.31/1.11 + |
| islands | 48,000 | 11.91/36.89 | 33.22/68.20 | 20.50/55.09 | 0.39/0.60 - | 0.50/0.69 - | 1.25/1.15 ? |
| spread | 32,000 | 28.21/57.86 | 29.95/48.92 | 32.27/48.95 | 0.89/1.09 ? | 0.78/1.19 ? | 0.88/0.95 ? |
| spread | 48,000 | 31.52/60.47 | 41.52/54.63 | 41.09/56.11 | 0.79/1.07 ? | 0.79/1.01 ? | 0.95/0.89 ? |

| Candidate vs control | Wins | Losses | Unresolved |
|---|---:|---:|---:|
| LB vs Gap32 | 0 | 6 | 10 |
| F8 vs Gap32 | 0 | 2 | 14 |
| F8 vs LB | 6 | 0 | 10 |

No candidate met the requirement to beat Gap32 at both sizes on a
contiguous and a separated shape without confirmed losses. Unresolved
cases cannot establish parity. The two-mode screen deliberately
requires more than a favorable search-only result or a win on A alone.

## Where the time goes

The timer records a split after matching rows. The last three columns
are medians of **per-call differences**, in ms. A reads coordinates and
writes locations. B groups by pack, visits the cache, resolves ordinals,
checks keys and scatters results back. Across the 96 Gap32 calls per
mode the median share after search is **36.4% A and 74.7% B**. Workload
sizes have equal weight by call. This aggregate cannot identify which
operation inside the residual dominates.

| Shape | Q | Gap32 search | LB search | F8 search | Gap32 after search | LB after search | F8 after search |
|---|---:|---:|---:|---:|---:|---:|---:|
| head | 32,000 | 6.42/7.08 | 6.28/12.03 | 7.54/6.73 | 4.64/20.84 | 4.69/24.61 | 5.19/27.57 |
| head | 48,000 | 8.19/8.39 | 7.00/8.91 | 8.89/8.29 | 4.51/37.44 | 3.52/35.44 | 3.05/36.15 |
| middle | 32,000 | 8.33/5.91 | 8.76/6.35 | 8.62/6.98 | 7.36/18.24 | 5.65/17.51 | 3.83/18.79 |
| middle | 48,000 | 10.71/9.26 | 16.61/12.83 | 9.05/12.67 | 6.78/36.24 | 8.87/50.87 | 6.64/38.92 |
| high | 32,000 | 6.50/6.72 | 6.30/7.23 | 7.08/7.90 | 4.79/13.13 | 4.08/19.46 | 4.54/15.66 |
| high | 48,000 | 8.63/8.28 | 8.04/10.53 | 8.91/8.37 | 4.48/33.80 | 4.46/37.85 | 3.94/32.94 |
| edges | 32,000 | 5.27/6.25 | 21.43/19.61 | 8.04/7.37 | 3.79/15.02 | 5.02/15.90 | 3.93/19.81 |
| edges | 48,000 | 7.51/10.77 | 22.56/27.46 | 7.09/15.09 | 3.60/33.52 | 3.11/31.55 | 3.14/77.10 |
| eight | 32,000 | 6.76/5.66 | 18.53/22.05 | 5.42/5.38 | 3.65/16.16 | 3.23/19.98 | 3.86/19.81 |
| eight | 48,000 | 7.08/8.93 | 25.13/33.76 | 9.52/10.20 | 4.27/38.11 | 4.61/53.10 | 4.91/36.18 |
| stripes | 32,000 | 6.14/5.62 | 20.50/19.60 | 6.23/5.39 | 4.02/16.44 | 3.86/15.13 | 4.24/18.19 |
| stripes | 48,000 | 7.72/10.95 | 23.85/21.03 | 8.25/6.21 | 3.77/36.65 | 5.00/42.36 | 4.23/29.69 |
| islands | 32,000 | 10.12/6.80 | 24.61/22.67 | 19.42/16.70 | 5.03/21.36 | 5.23/19.29 | 5.29/18.83 |
| islands | 48,000 | 7.37/7.90 | 28.45/32.42 | 17.26/20.32 | 4.28/29.00 | 4.44/35.19 | 4.77/35.48 |
| spread | 32,000 | 20.69/25.48 | 23.09/25.08 | 24.92/26.74 | 6.69/33.50 | 6.86/22.38 | 7.83/22.80 |
| spread | 48,000 | 22.79/21.56 | 27.51/27.22 | 29.94/24.50 | 10.32/40.87 | 11.98/27.59 | 13.24/29.45 |

The host is shared and the series is short. For example, on edges/48k
the B residual for F8 reaches a median 77.10 ms despite identical
pack visits. Keep this noisy cell in the comparison. A second,
independent series would be needed to characterize latency tails or
explain the variability.

## Why internal gaps matter

The [offline rank replay](../../../tools/repository-pack-lab/v1_fanout_work.py)
streams the deterministic source IDs, retains ranks just for the query
union and verifies hit counts and the first-byte histogram. It computes
**linear cursor advances**. These include the step after a match. They
exclude binary and exponential probes, bucket jumps and all other costs.
They describe work implied by the input, without instrumenting a timed
search or claiming counts of CPU instructions or page faults.

For a gap of g rows from the current cursor up to the next lower bound,
Gap32 advances linearly over min(g, 32) rows. LB omits the initial gap
and walks the rest. F8 omits the gap before each requested bucket and
walks from the bucket start. The last column counts gaps strictly longer
than 32 rows, including a possible initial gap.

| Shape | Q | Gap32 | LB | F8 | Gaps > 32 |
|---|---:|---:|---:|---:|---:|
| head | 32,000 | 247,000 | 249,619 | 249,262 | 359 |
| head | 48,000 | 249,389 | 249,618 | 249,365 | 38 |
| middle | 32,000 | 247,590 | 250,296 | 249,804 | 368 |
| middle | 48,000 | 250,106 | 250,308 | 250,026 | 38 |
| high | 32,000 | 246,969 | 249,805 | 249,400 | 366 |
| high | 48,000 | 249,506 | 249,796 | 249,584 | 47 |
| edges | 32,000 | 246,604 | 999,988 | 248,720 | 348 |
| edges | 48,000 | 248,819 | 999,997 | 248,877 | 49 |
| eight | 32,000 | 247,362 | 906,465 | 249,648 | 375 |
| eight | 48,000 | 249,964 | 906,478 | 249,865 | 57 |
| stripes | 32,000 | 247,560 | 976,607 | 249,313 | 396 |
| stripes | 48,000 | 250,238 | 976,622 | 249,556 | 74 |
| islands | 32,000 | 251,475 | 997,039 | 622,824 | 627 |
| islands | 48,000 | 255,310 | 997,053 | 623,497 | 304 |
| spread | 32,000 | 654,104 | 999,936 | 992,600 | 11,117 |
| spread | 48,000 | 799,636 | 999,997 | 994,958 | 9,667 |

At 48k on stripes, F8 and Gap32 each advance about 250k rows while LB
advances 977k. On islands, F8 advances 623k rows and Gap32 only 255k.
Spread illustrates why this quantity is diagnostic. Gap32 saves linear
steps but also searches thousands of short gaps.

## Scope and reproducibility

[Run 004 raw observations](data/REPO-INDEX-005-20261230-004/results.json)
were collected at `6defc7ccafe5c418edac085b6e8e308a1fcd5764` on
Linux x64, AMD EPYC 9V74, .NET 10.0.8 Release JIT with tiering disabled.
Use the [protocol](../../../tools/repository-pack-lab/V1-FANOUT.md)
to rebuild the corpus and repeat the comparison. The retained files
support the following checks without timing again.

```bash
lab=tools/repository-pack-lab
run=docs/research/results/data/REPO-INDEX-005-20261230-004
python3.14 -B "$lab/v1_fanout.py" "$run" --audit
python3.14 -B "$lab/v1_fanout_work.py" "$run"
```

- The independent decoder verified 1M SHA-256 frames and reproduced
  every ordered answer and all 256 counts. The two windows exclude all
  ordinals used for selection in runs 002 and 003. Shapes of a given
  size can overlap. Q, window, shape order and A/B order change together.
  Compare plans within each workload.
- Across the 16 inputs there are 640,000 queries and 480,000 hits,
  counting each input once. All cases touch 1,024 packs. All 576 timed
  calls and 96 warmups were checked. Each B call visits every pack
  once. The cache recorded 344,064 hits including warmup, no additional
  opens or evictions and a charge of 64,172,032 bytes under 64 MiB.
- The 333 extra synthetic checks cover common prefixes, wrong suites,
  copies, gaps and bucket boundaries. The timed corpus has one row per
  key. Sorting, rebuild, directory construction, cache fill and output
  verification are outside the query timer. This is resident lookup
  evidence. It leaves cold I/O, RSS, NativeAOT speed, payload reads and
  larger segment sizes open.

## Next comparison

Retain A as the reference. For B time grouping, verified frame lookup
and scatter separately, keeping the exact answers and pack visit order.
Vary the number of touched packs at fixed Q and include real alternate
locations. Test the value of the prefix directory separately for point
queries and cold reads in E1. That workload may value a bounded initial
range even when a dense resident batch gains little.
