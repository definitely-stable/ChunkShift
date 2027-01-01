# REPO-LOC-002 · Direct A lookup across overlapping levels

**REPO-LOC-002/EVIDENCE-20270101-001** · Refs #146 and #145.
[Protocol](../../../tools/repository-pack-lab/V1-QUALIFICATION.md) ·
[Placement contract](../../architecture/REPOSITORY-LOCALITY-146.md) ·
[Earlier multi-version comparison](REPO-LOC-001-EVIDENCE-20261227-001.md).

## Scope

The earlier study compared strict reuse, ingest bridging, maintenance-only
placement and hybrid policies. This follow-up tests the index and the
ability to evaluate a proposed alternate against a pinned active set.
Normal ingest stays strict. The new advisory check requires a complete
verified alternate, an explicit request cost, a remaining physical byte
budget and a copy cap. A test exercises two real source packs and one
staged replacement for three requested keys, including one repeated use.
The active plan touches two packs and two coalesced ranges. With the new
copy it needs one pack and one range. The test compares plans to restored
bytes and actual transfers for both raw and Zstd across append, compaction
and rebuild. This fixture establishes functionality only. It cannot
calibrate production duplication thresholds. No pack is removed.

## Matched trials

Each worker runs the 12 cells in the order defined in the protocol.
Linux x64, AMD EPYC 9V74, .NET 10.0.16, SDK 11.0.101, Release, process
affinity CPU 0, tiering disabled. No rows dropped. Run IDs use
`REPO-LOC-002/RUN-20270101-NNN-REV-linux-x64`. Each paired ratio below
is candidate elapsed time divided by control elapsed time. The control
at `874fd0d` has the original implementation and the identical lab.
Input catalogs and the count and position witnesses matched in every
pair. Synthetic frames are placeholders. Initial validation is outside
the timed calls.

* [001–004](data/REPO-LOC-002-20270101-001/initial.json) compared the
  control, `183fb1d` twice, then the control. Reusing the verified
  query range and delaying a full merge until a second layer matched
  reduced work on sparse deltas. **DEFER** that variant alone. In
  the overlap workload both orders were slower at every size, with
  ratios 1.030/1.403, 1.108/1.136 and 1.157/1.145.
* [005–008](data/REPO-LOC-002-20270101-001/groups.json) repeated the
  same order with `cc8f316`. Scan at most four prior pack identities
  directly and build a map when admitting a fifth. Continue checking
  exact descriptor and frame equality, logical length, copy and combined
  segment bounds. Every multilayer ratio was below 1.0, but a build
  overlapped the last control and the single-layer ratios ranged from
  0.456 to 1.608. These numbers alone are too noisy to estimate speedup.

| Profile | Query count | First order | Reverse order | Resident image bytes |
|---|---:|---:|---:|---:|
| Stable control | 64 | 0.456 | 0.941 | 8,129,068 |
| Stable control | 4,096 | 0.788 | 1.608 | 8,129,068 |
| Stable control | 131,072 | 0.653 | 1.028 | 8,129,068 |
| Sparse | 64 | 0.491 | 0.791 | 8,328,232 |
| Sparse | 4,096 | 0.391 | 0.504 | 8,328,232 |
| Sparse | 131,072 | 0.469 | 0.341 | 8,328,232 |
| Overlap | 64 | 0.751 | 0.439 | 16,529,420 |
| Overlap | 4,096 | 0.921 | 0.607 | 16,529,420 |
| Overlap | 131,072 | 0.722 | 0.236 | 16,529,420 |
| All copies | 64 | 0.729 | 0.773 | 32,516,272 |
| All copies | 4,096 | 0.988 | 0.167 | 32,516,272 |
| All copies | 131,072 | 0.568 | 0.140 | 32,516,272 |

Both lanes reported zero managed bytes allocated during the measured
loops in these two trials. Query arrays, images, cursor objects and first
use of merge scratch were outside the interval. Live image capacity
matched exactly. The new cursor stores two additional query offsets per
layer. Longer copy groups still require bounded per-key scratch.

## Repeat after builds and tests finished

[009–012](data/REPO-LOC-002-20270101-001/quiet.json) used the same
control and `cc8f316` in the same order on CPU 0. No other project builds
or tests ran concurrently. Each time is the median in microseconds per
batch. The reverse pair is displayed with its control first for ease of
comparison. Ratios use unrounded values.

| Profile | Keys | Base 009 | New 010 | Ratio | Base 012 | New 011 | Ratio |
|---|---:|---:|---:|---:|---:|---:|---:|
| stable | 64 | 25.44 | 27.75 | 1.091 | 35.30 | 27.65 | 0.783 |
| stable | 4,096 | 1,106.37 | 1,385.79 | 1.253 | 1,518.39 | 1,191.98 | 0.785 |
| stable | 131,072 | 55,531.85 | 18,396.10 | 0.331 | 35,656.25 | 19,965.50 | 0.560 |
| sparse | 64 | 80.71 | 109.25 | 1.354 | 68.26 | 67.96 | 0.996 |
| sparse | 4,096 | 5,961.72 | 4,808.70 | 0.807 | 7,214.37 | 3,164.61 | 0.439 |
| sparse | 131,072 | 230,144.70 | 51,427.65 | 0.223 | 132,078.20 | 106,020.30 | 0.803 |
| overlap | 64 | 361.38 | 280.63 | 0.777 | 280.54 | 213.09 | 0.760 |
| overlap | 4,096 | 14,481.83 | 10,509.44 | 0.726 | 11,918.76 | 7,117.96 | 0.597 |
| overlap | 131,072 | 255,382.60 | 131,864.85 | 0.516 | 271,722.95 | 162,311.20 | 0.597 |
| ties | 64 | 439.34 | 225.95 | 0.514 | 408.00 | 168.58 | 0.413 |
| ties | 4,096 | 42,677.97 | 20,110.52 | 0.471 | 16,554.74 | 11,989.49 | 0.724 |
| ties | 131,072 | 232,708.25 | 194,139.90 | 0.834 | 282,531.65 | 167,175.30 | 0.592 |

The candidate took less time in 17 of 18 multilayer comparisons, including
all 12 at 4,096 and 131,072 keys. The median of the 18 paired ratios was
0.661. Sparse batches of 64 took 35.4% longer in one order and
were nearly tied in the other. Even the stable single-layer control varied
from 0.331 to 1.253. These are short, correlated observations on a shared
machine. They do not predict a production speedup. Measured managed
allocation remained zero and resident image sizes matched. This
iteration retains the same GlobalIndex.cs as `cc8f316`.

**ADOPT** the bounded small-group scan and cursor changes for the prototype.
Before a release decision, repeat the small sparse workload with isolated
CPU resources and report latency distributions across independent workers.


## Sparse follow-up on the integrated branch

[013–016](data/REPO-LOC-002-20270101-001/suffix.json) and
[017–020](data/REPO-LOC-002-20270101-001/suffix-quiet.json) use the
same protocol and worker as above. Both compare the pre-change #146
branch at `db31e3b` with `aeb44bc`, rebased on main after #643. The
first block overlapped compilation and tests. Retain it for diagnostics.
The repeat ran without other project builds or tests. Each process was
restricted to CPU 0 on the shared Linux host. The process CPU median is
included to distinguish CPU work from elapsed time under contention.

For multilayer queries only, bypass the initial linear probes in a layer
when the unconsumed suffix has at least eight rows per position in the
current query interval. This is a local search heuristic. Binary search
uses the same verified key and parent columns, leaving the full key and
physical equality checks in force. A full walk never uses this heuristic.
It requires no extra resident table.

| Run IDs | Profile | Keys | Base µs | New µs | New/base | Base CPU µs | New CPU µs |
|---|---|---:|---:|---:|---:|---:|---:|
| 013/014 | sparse | 64 | 140.95 | 145.10 | 1.029 | 77.09 | 70.53 |
| 016/015 | sparse | 64 | 63.62 | 43.21 | 0.679 | 63.62 | 43.21 |
| 017/018 | stable | 64 | 34.79 | 32.07 | 0.922 | 34.79 | 32.09 |
| 020/019 | stable | 64 | 24.49 | 24.46 | 0.999 | 24.49 | 24.46 |
| 017/018 | stable | 4,096 | 1,402.00 | 1,450.22 | 1.034 | 1,402.34 | 1,450.56 |
| 020/019 | stable | 4,096 | 1,297.61 | 1,635.65 | 1.261 | 1,298.00 | 1,636.06 |
| 017/018 | stable | 131,072 | 22,858.55 | 20,242.65 | 0.886 | 22,864.50 | 20,246.50 |
| 020/019 | stable | 131,072 | 17,316.85 | 19,949.65 | 1.152 | 17,326.00 | 19,956.00 |
| 017/018 | sparse | 64 | 65.87 | 44.12 | 0.670 | 64.81 | 44.12 |
| 020/019 | sparse | 64 | 65.25 | 63.01 | 0.966 | 65.25 | 63.02 |
| 017/018 | sparse | 4,096 | 3,028.08 | 5,270.70 | 1.741 | 3,042.50 | 5,270.97 |
| 020/019 | sparse | 4,096 | 2,592.53 | 6,061.47 | 2.338 | 2,595.47 | 6,061.97 |
| 017/018 | sparse | 131,072 | 57,819.35 | 72,876.15 | 1.260 | 57,825.00 | 72,879.50 |
| 020/019 | sparse | 131,072 | 54,370.35 | 38,065.65 | 0.700 | 54,375.00 | 38,098.00 |
| 017/018 | overlap | 64 | 178.81 | 108.69 | 0.608 | 178.80 | 108.67 |
| 020/019 | overlap | 64 | 154.72 | 79.14 | 0.512 | 154.72 | 79.14 |
| 017/018 | overlap | 4,096 | 8,269.19 | 18,852.86 | 2.280 | 8,268.94 | 17,674.16 |
| 020/019 | overlap | 4,096 | 8,164.27 | 15,271.37 | 1.871 | 8,162.62 | 14,955.31 |
| 017/018 | overlap | 131,072 | 130,760.00 | 114,682.80 | 0.877 | 130,764.00 | 114,676.50 |
| 020/019 | overlap | 131,072 | 303,534.80 | 107,629.80 | 0.355 | 271,521.50 | 107,627.50 |
| 017/018 | ties | 64 | 217.14 | 131.34 | 0.605 | 217.12 | 131.34 |
| 020/019 | ties | 64 | 200.60 | 112.09 | 0.559 | 200.60 | 110.40 |
| 017/018 | ties | 4,096 | 15,350.18 | 24,656.25 | 1.606 | 15,349.28 | 24,655.62 |
| 020/019 | ties | 4,096 | 11,510.81 | 27,179.58 | 2.361 | 11,512.53 | 27,171.94 |
| 017/018 | ties | 131,072 | 114,295.35 | 209,876.05 | 1.836 | 114,298.50 | 209,870.00 |
| 020/019 | ties | 131,072 | 113,809.10 | 159,650.60 | 1.403 | 113,804.50 | 159,645.50 |

**REJECT** the unrestricted suffix probe. At 4,096 positions all three
multilayer profiles regressed in both orders.

[021–024](data/REPO-LOC-002-20270101-001/bounded.json) compare the same
control with `24bd28c`. Decide once per interval. Require at most 128
queries covered by the current segment and at least eight segment keys
per covered query. Longer runs retain the existing scan. These thresholds
are local tuning choices, outside the format.

| Run IDs | Profile | Keys | Base µs | New µs | New/base | Base CPU µs | New CPU µs |
|---|---|---:|---:|---:|---:|---:|---:|
| 021/022 | stable | 64 | 30.35 | 31.75 | 1.046 | 30.40 | 31.76 |
| 024/023 | stable | 64 | 45.07 | 31.37 | 0.696 | 45.07 | 31.37 |
| 021/022 | stable | 4,096 | 1,383.60 | 3,322.07 | 2.401 | 1,383.91 | 3,322.41 |
| 024/023 | stable | 4,096 | 1,646.07 | 1,459.96 | 0.887 | 1,645.12 | 1,460.34 |
| 021/022 | stable | 131,072 | 16,723.75 | 18,204.00 | 1.089 | 16,730.00 | 18,211.50 |
| 024/023 | stable | 131,072 | 18,237.75 | 17,792.00 | 0.976 | 18,245.50 | 17,797.00 |
| 021/022 | sparse | 64 | 59.76 | 69.93 | 1.170 | 59.73 | 69.94 |
| 024/023 | sparse | 64 | 68.25 | 42.26 | 0.619 | 68.25 | 42.27 |
| 021/022 | sparse | 4,096 | 2,572.40 | 2,946.62 | 1.145 | 2,572.69 | 2,946.94 |
| 024/023 | sparse | 4,096 | 3,266.36 | 3,037.89 | 0.930 | 3,266.69 | 3,038.25 |
| 021/022 | sparse | 131,072 | 43,285.45 | 41,639.75 | 0.962 | 43,283.00 | 41,634.00 |
| 024/023 | sparse | 131,072 | 43,846.45 | 42,762.05 | 0.975 | 43,852.50 | 42,771.00 |
| 021/022 | overlap | 64 | 162.23 | 101.71 | 0.627 | 161.16 | 101.70 |
| 024/023 | overlap | 64 | 178.64 | 96.25 | 0.539 | 178.51 | 96.26 |
| 021/022 | overlap | 4,096 | 15,110.29 | 8,054.79 | 0.533 | 11,770.78 | 8,055.06 |
| 024/023 | overlap | 4,096 | 9,489.71 | 8,551.38 | 0.901 | 9,489.03 | 8,549.56 |
| 021/022 | overlap | 131,072 | 110,903.90 | 119,659.20 | 1.079 | 110,900.50 | 119,519.00 |
| 024/023 | overlap | 131,072 | 141,289.95 | 107,010.65 | 0.757 | 141,295.00 | 107,008.00 |
| 021/022 | ties | 64 | 481.93 | 133.06 | 0.276 | 330.57 | 133.06 |
| 024/023 | ties | 64 | 197.89 | 137.09 | 0.693 | 197.88 | 136.92 |
| 021/022 | ties | 4,096 | 15,274.68 | 14,600.44 | 0.956 | 15,227.34 | 14,583.69 |
| 024/023 | ties | 4,096 | 18,446.50 | 13,660.81 | 0.741 | 17,019.97 | 13,657.88 |
| 021/022 | ties | 131,072 | 103,908.65 | 108,971.95 | 1.049 | 103,885.50 | 108,970.00 |
| 024/023 | ties | 131,072 | 146,360.30 | 136,490.10 | 0.933 | 146,243.50 | 136,075.50 |

The fresh-process sparse results split by order (1.170 and 0.619).
Even the unchanged single-layer path varied substantially. To compare the
same warm workers with less time between samples, run one more probe.

### Interleaved 64-key comparison

[025](data/REPO-LOC-002-20270101-001/interleaved/sparse.json) is
`REPO-LOC-002/RUN-20270101-025-24bd28c-linux-x64`. One lab executable,
two separate processes, loaded with the corresponding Repository assembly
from each Release build. Use CPU 0, tiering off, one active worker at a
time. Alternate order on every pair. Keep the two warmup pairs in the data
but calculate medians from the next 24. Each sample has 256 calls. Both
workers verify full physical hits before timing, then check count and
position witness on each sample. Each opened four segments exactly once,
retained 8,328,232 image bytes and allocated zero managed bytes inside
the loop. A concurrent GC experiment used the shared host.

| Order | Base median µs | New median µs | Median paired ratio | Faster pairs |
|---|---:|---:|---:|---:|
| Base first | 59.81 | 37.73 | 0.638 | 11/12 |
| Candidate first | 59.26 | 38.71 | 0.621 | 12/12 |

**ADOPT** the short-run bound for the prototype. The interleaved comparison
supports a reduction in typical warm sparse lookup work in both orders.
Individual samples can still regress. Neither tail latency on other hosts
nor cold storage performance is established. Larger batches do not enter
the shortcut when their covered intervals exceed 128. No thresholds or
format fields were changed in the single-layer search.

## Decision limits

Keep direct A and exact physical comparison. Automatic alternate placement
remains **DEFER**. Before retiring a pack, require complete marks across all
retained roots and pins and actual verification of a surviving copy outside
the retirement set. The prototype checks an external mark stream against
one pinned snapshot. GC fencing and deletion belong to #147.
