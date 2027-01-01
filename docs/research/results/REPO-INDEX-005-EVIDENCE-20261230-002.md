# REPO-INDEX-005 · A dense batch can still have long gaps

**REPO-INDEX-005/EVIDENCE-20261230-002** · Refs #145, #148 · RUNNING

**Keep the provisional 1:32 control. DEFER production selection.**
The tested sizes do not establish a universal crossover. Direct A stays
the baseline. The new bounded scan (Gap32) clears the two-mode screen at
all three sizes for the high interval and only one of three sizes for
separated intervals. That misses the [rule for advancing it](../../../tools/repository-pack-lab/V1-THRESHOLD.md).
Keep it available as a lab comparator. Preserve the earlier Fixed24 and
[run 001](REPO-INDEX-005-EVIDENCE-20261230-001.md) controls.

## Readout

- For spread, ordinary gallop wins at 10k and 16k. From 24k through 64k
  neither direction clears the screen. The exact switch remains open.
- In the last eighth of key space (tail), ordinary gallop wins at **8/8**
  sizes. With 32 separated intervals (bands) it wins **6/8**, through
  40k. Forcing a longer initial step gives no two-mode win against
  ordinary gallop and loses once at 40k in tail.
- The previous dispatcher changes from gallop at 31,250 to merge at
  31,251 for this segment. At 31,251 the forced gallop gains **4.83× A
  and 1.88× warm B** in tail. Even adjacent sizes can change many final
  keys because misses are generated after sorting. Use within-size
  comparisons throughout.
- For dense requests the original merge walks from zero. It reads almost
  the full segment for a request concentrated at the high end. Gap32
  limits each sequential search to 32 entries before using a lower bound
  with exponential steps. It needs no new segment column, query sampling,
  prefix distribution assumption or persisted metadata.

## Run 002 · Forced kernels

One sorted resident partition with 1M distinct SHA-256 IDs and 1,024
packs. Use [the same verified fixture](REPO-PACK-001-EVIDENCE-20261230-004.md)
for each plan. Every fourth sorted key becomes a last-bit miss. Tail and
bands select 32 of 256 possible first bytes. These are synthetic ranges
in key order. All queries still span 1,023 or 1,024 physical packs. With
a 64 MiB charge limit, B retains 64,172,032 bytes and 1,024 leases.
A reads direct coordinates. No measured query opens or evicts an index.

Each time cell is **direct A / warm B**, median milliseconds. Each
ratio is the median of six **paired** control/candidate times. It can
differ from the ratio of the two medians. A `+` needs ≥1.10× and five
wins in six trials in **each** mode. A `-` means the reverse comparison cleared that rule.
A `?` is unresolved. G starts at step one, G8 starts at eight. The
1:32 proxy chooses forced G through 31,250 and forced merge above.
Actual dispatch cost is included in run 003.

| Shape | Q | Merge ms | G ms | G8 ms | Merge/G | Proxy/G8 | G/G8 |
|---|---:|---:|---:|---:|---:|---:|---:|
| spread | 10,000 | 72.37/61.29 | 30.57/26.30 | 27.81/34.25 | 1.76/1.93 + | 1.22/0.88 ? | 1.22/0.88 ? |
| spread | 16,000 | 25.90/29.37 | 15.92/20.52 | 14.09/22.67 | 1.35/1.45 + | 1.13/0.92 ? | 1.13/0.92 ? |
| spread | 24,000 | 29.73/34.54 | 22.65/35.70 | 28.84/28.91 | 1.20/1.04 ? | 0.95/1.11 ? | 0.95/1.11 ? |
| spread | 31,250 | 28.14/66.03 | 25.92/52.33 | 25.35/61.97 | 1.19/1.35 ? | 1.07/0.94 ? | 1.07/0.94 ? |
| spread | 31,251 | 55.69/48.46 | 42.22/54.52 | 48.11/38.96 | 1.08/1.08 ? | 1.17/1.18 ? | 0.99/1.19 ? |
| spread | 40,000 | 52.77/58.72 | 42.56/71.20 | 45.71/64.52 | 1.31/1.00 ? | 1.14/0.98 ? | 0.93/1.12 ? |
| spread | 48,000 | 69.24/111.55 | 66.20/88.74 | 75.01/99.40 | 1.02/1.22 ? | 0.97/1.14 ? | 0.76/0.93 ? |
| spread | 64,000 | 87.44/122.17 | 75.19/111.64 | 73.67/107.11 | 1.16/1.09 ? | 1.32/1.00 ? | 1.02/0.96 ? |
| tail | 10,000 | 35.78/45.31 | 6.38/14.59 | 6.15/17.39 | 5.57/3.26 + | 0.88/0.95 ? | 0.88/0.95 ? |
| tail | 16,000 | 59.27/38.37 | 11.42/15.56 | 16.58/14.36 | 5.96/2.37 + | 0.72/1.34 ? | 0.72/1.34 ? |
| tail | 24,000 | 27.62/45.54 | 5.05/19.70 | 5.63/16.14 | 5.38/2.71 + | 0.90/1.00 ? | 0.90/1.00 ? |
| tail | 31,250 | 31.27/50.12 | 6.26/27.69 | 7.49/27.09 | 4.47/1.85 + | 0.95/0.97 ? | 0.95/0.97 ? |
| tail | 31,251 | 23.29/36.72 | 4.79/17.59 | 5.67/17.11 | 4.83/1.88 + | 3.93/2.20 + | 0.80/1.10 ? |
| tail | 40,000 | 48.33/61.24 | 12.45/33.83 | 17.67/45.94 | 4.10/1.90 + | 3.23/1.33 + | 0.66/0.76 - |
| tail | 48,000 | 24.63/58.09 | 8.11/40.99 | 8.11/51.60 | 3.31/1.35 + | 3.24/1.07 ? | 0.98/0.93 ? |
| tail | 64,000 | 34.65/80.59 | 15.36/45.10 | 17.26/53.70 | 2.88/1.77 + | 2.26/1.55 + | 0.98/0.85 ? |
| bands | 10,000 | 25.94/24.88 | 4.36/8.60 | 4.66/8.86 | 5.00/3.02 + | 1.06/1.12 ? | 1.06/1.12 ? |
| bands | 16,000 | 36.03/30.25 | 6.71/12.26 | 5.76/12.83 | 4.46/2.48 + | 1.10/1.01 ? | 1.10/1.01 ? |
| bands | 24,000 | 26.05/42.67 | 6.16/15.81 | 6.10/16.42 | 4.28/2.41 + | 1.01/0.96 ? | 1.01/0.96 ? |
| bands | 31,250 | 27.38/35.06 | 11.37/22.03 | 7.40/21.03 | 2.88/1.57 + | 1.15/1.01 ? | 1.15/1.01 ? |
| bands | 31,251 | 23.85/76.80 | 11.40/30.79 | 8.71/37.44 | 2.45/1.77 + | 2.69/1.79 + | 1.07/0.91 ? |
| bands | 40,000 | 24.70/50.13 | 6.31/27.32 | 6.35/22.70 | 3.84/1.77 + | 4.18/2.33 + | 0.98/1.27 ? |
| bands | 48,000 | 31.50/51.56 | 8.93/33.99 | 10.14/41.34 | 4.37/1.55 ? | 3.41/1.22 ? | 0.90/1.05 ? |
| bands | 64,000 | 41.36/69.26 | 13.71/55.63 | 16.20/54.49 | 2.75/1.14 ? | 2.33/1.33 + | 0.86/0.87 ? |

## Run 003 · Actual dispatch with a local scan limit

Use the same inputs and result projections at three sizes above 31,250.
Reference is the original Sparse32 dispatcher. The final two columns
show Gap32 wins and the minimum/maximum paired speedups. The timings
include all search, grouping and result writes with the same cache and
answer checks. Ratios are computed within this run only.

| Shape | Q | Sparse32 ms | Gap32 ms | Sparse32/Gap32 | A wins [range] | B wins [range] |
|---|---:|---:|---:|---:|---:|---:|
| spread | 31,251 | 34.87/44.38 | 32.94/43.13 | 1.14/1.18 ? | 4/6 [0.78, 1.39] | 4/6 [0.70, 1.83] |
| spread | 40,000 | 27.84/56.30 | 29.16/67.73 | 0.98/0.91 ? | 2/6 [0.87, 1.23] | 2/6 [0.64, 1.31] |
| spread | 64,000 | 38.38/83.91 | 35.36/65.82 | 1.03/1.31 ? | 4/6 [0.80, 1.45] | 4/6 [0.60, 2.05] |
| tail | 31,251 | 25.59/38.42 | 5.66/18.29 | 4.30/1.82 + | 6/6 [1.46, 6.68] | 5/6 [0.45, 3.63] |
| tail | 40,000 | 20.46/38.89 | 5.98/19.67 | 3.56/1.87 + | 6/6 [3.21, 4.75] | 6/6 [1.73, 3.08] |
| tail | 64,000 | 23.49/49.68 | 6.90/28.76 | 3.27/1.73 + | 6/6 [2.84, 4.09] | 6/6 [1.04, 3.20] |
| bands | 31,251 | 20.74/37.37 | 6.08/24.45 | 3.75/1.79 ? | 6/6 [2.98, 5.74] | 4/6 [0.57, 2.62] |
| bands | 40,000 | 22.83/38.21 | 6.04/29.02 | 3.60/1.41 ? | 6/6 [1.64, 4.42] | 4/6 [0.38, 1.76] |
| bands | 64,000 | 30.00/63.77 | 6.44/51.12 | 4.19/1.31 + | 6/6 [2.60, 5.47] | 5/6 [0.88, 1.40] |

On direct A, Gap32 won all 36 localized pairs. On warm B the bands cases
at 31,251 and 40,000 won only four pairs each. In spread at 40k both
medians move in the wrong direction. The predeclared requirement was
two qualifying sizes per localized shape with no spread loss. There is
insufficient evidence to replace the current dispatch. Reusing the
original inputs limits generalization.

## Integrity and scope

| Series | Source | Distinct workloads | Q sum | Hit sum | Timed calls | Synthetic checks | Warm visits including warmup |
|---|---|---:|---:|---:|---:|---:|---:|
| [002 raw](data/REPO-INDEX-005-20261230-002/results.json) | `99cdf5329398885abf1b96c292932342a6acee37` | 24 | 793,503 | 595,131 | 864 | 420 | 516,054 |
| [003 raw](data/REPO-INDEX-005-20261230-003/results.json) | `06059e094b08768327f17848bef18c88205949a0` | 9 | 405,753 | 304,317 | 216 | 213 | 129,024 |

Q and hits count each workload once. The Python oracle regenerated
every key from the 8-byte payload, checked all frames and matched
the ordered answer digest. Run 003 pins the raw 002 file by SHA-256,
rebuilds the same source and reuses the nine relevant projections.
Every invocation resets buffers before timing and checks all answer
fields afterward. Cache hit totals include one warmup per plan per
case. The extra three Gap32 checks force 31, 32 and 33 skipped rows.
The [offline tests](../../../tools/repository-pack-lab/test_v1_studies.py)
bind the two runs, source corpus and dispatch and exercise invalid records.

Both series ran serially on a shared Linux x64 AMD EPYC 9V74 host,
.NET 10 Release JIT with tiering disabled. Source hashes, exact binary
digests, host, runtime, commands, observed projections and every time
are in the raw files. Use the [protocol](../../../tools/repository-pack-lab/V1-THRESHOLD.md)
for reproduction. The timing ranges and spread rows show substantial
host variability. All blocks remain included. The screen is descriptive.
These measurements do not establish tail latency, cold-page cost, total
RSS, payload I/O, NativeAOT speed, larger segment speed or any advantage
of an MPHF or compressed static function.

## Next discriminating comparison

Use independent batches, rotating physical pack windows and held-out
keys. Add a low interval, a middle interval and changing numbers of
bands to separate prefix cost from internal gaps. Compare Gap32 with
a merge starting at a binary lower bound and with a prefix directory.
Time search and resolution separately as well as end-to-end to isolate
B's pack visits. Keep multi-copy, full miss and foreign-suite controls.
Then test cache pressure and real coalesced ranges within a shared
reader budget. The [E1 candidate review](../REPO-INDEX-001-STATIC-FUNCTIONS-20261230.md)
keeps the same batch controls for any future static accelerator.
