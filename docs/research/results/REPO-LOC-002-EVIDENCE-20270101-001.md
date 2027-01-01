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
allocation remained zero and resident image sizes matched. The final
prototype retains the same GlobalIndex.cs as `cc8f316`.

**ADOPT** the bounded small-group scan and cursor changes for the prototype.
Before a release decision, repeat the small sparse workload with isolated
CPU resources and report latency distributions across independent workers.

## Decision limits

Keep direct A and exact physical comparison. Automatic alternate placement
remains **DEFER**. Before retiring a pack, require complete marks across all
retained roots and pins and actual verification of a surviving copy outside
the retirement set. The prototype checks an external mark stream against
one pinned snapshot. GC fencing and deletion belong to #147.
