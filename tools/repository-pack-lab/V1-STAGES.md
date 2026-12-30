# REPO-INDEX-005 · Warm BatchLocate after search

Refs #145, #148. Run 005 investigates the post-search share of warm
indirect B in [run 004](V1-FANOUT.md). Direct A remains the addressing
baseline. Use Gap32 throughout on the same resident segment of 1,000,000
unique SHA-256 IDs in 1,024 immutable packs. Keep Fixed24 and all
production paths unchanged. This study measures locations only.

## Requests and controls

Replay all eight original shapes at each of Q = 32,000 and Q = 48,000.
Require equality with the independent ordered answers in run 004. Only
these 16 cases enter the comparison to its 74.7% median. Use spread as
the full-width point of a separate five-point series at each Q.

For P = 64, 128, 256, 512 and 1,024 packs, take Q keys. At zero-based
position i use file `(origin + 405 * (i mod P)) mod 1024` and ordinal
`(first + floor(i / P)) mod 976`. Use (first, origin) = (544, 137)
and (736, 701), respectively. The cycle uses ordinals common to every
file. Sort by ID, toggle the last bit at positions 3, 7, …, and sort
again. Verify distinct queries, exactly 75% hits, no copies, P touched
packs, and identical projections across modes. P = 1,024 reproduces
spread exactly. Smaller P changes the IDs, hit density per pack, ordinal
locality and sometimes wraps the window. Cases can overlap. Compare
within a size and avoid interpreting a slope as a unit cost per pack.

Prime the same 64 MiB charge-limited LRU with all 1,024 pack indexes.
Keep the entire cache warm even when only 64 packs are visited. Each B
call visits every touched pack once in pack-table order. Check charge,
hits, opens, evictions, bypasses and the complete LRU order after every B
call. Check the ordered result projection on every call, including warmup.
Compare with a Python pack decoder, including the minimum and maximum
nonempty group sizes and SHA-256 of all 1,024 little-endian Int32 hit
counts in pack-table order. Preserve the exact prior file digest.

## Boundaries and schedule

Use one Linux x64 Release JIT worker with tiering off. For each size in
ascending order use the original shape order followed by P = 512, 256,
128, 64. Warm each case in order 012 once. Record six blocks with mode
orders 012, 210, 120, 021, 201 and 102 per case. Reverse case traversal
in alternate blocks starting with the second. Exclude rebuilding, query
preparation, reset, priming, projection and verification. Retain all
integer Stopwatch ticks with their frequency.

0. **Direct A** finds matching rows then reads coordinates and stores
   the results in query order.
1. **Fused B** finds the same rows, groups them by counting sort, then
   visits warm indexes. Each verified indirect lookup writes straight
   to its output position. Keep the usual loop as control, with one
   extra boundary timestamp after grouping.
2. **Staged B** follows the same traversal. In each callback, time two
   loops with three timestamps per pack. Gather reads the permutation,
   matches and keys, resolves the frame ordinal with the pack index,
   verifies key and pack identity and writes contiguous scratch. Scatter
   reads scratch and the permutation and stores the result in its
   original position. Reuse an array sized to the largest pack (977
   locations). No per-row clocks or payload reads.

For each observation require `total = search + group + resolve`.
Group is zero in A. In staged B compute the residual per call as
`resolve - gather - scatter`. It includes traversal, LRU visits, callback
boundaries, clocks and bookkeeping. Zeros for gather and scatter in
the controls mean the split was unavailable. The staged path changes
the memory traffic and instruction schedule. Its shares cannot recover
the exact components of the historical fused loop.

## Reporting rule

Recompute the median of per-call fractions `(total - search) / total`
for the 16 original cases in fused B. For an additive breakdown use
the arithmetic mean of per-call stage fractions in staged B, both
relative to the full call and to post-search time. Report phase medians
within each fixed-size case, paired fused B/A total ratios and paired
staged/fused post-search ratios within the same case and block. Use
the latter to describe perturbation, including its spread. Compute
differences before aggregation. Keep all observations. Prioritize a
phase for follow-up only if it is the largest median post-search
component in a majority of the original cases and a majority of the
widths at **each** size. This descriptive study selects no new default.

## Supplementary run 006 with alternate locations

Keep these five cases separate from the 16 replays and the two
width series above. Check whether the same stage dominates in a
smaller index with real alternative locations. Reuse the mixed scale
fixture of 57,600 distinct keys and 64,000 locations in 128 packs,
including 6,400 keys with Raw and zstd copies in adjacent numbered
files. The LRU holds all indexes. The diagnostic array holds 500 rows.
Use the same mode orders, alternating case traversal, clocks, answer
checks and reporting rule. No payload reads during timing.

| Q | Pack counts in initial order |
|---:|---|
| 32,000 | 128, 96, 80 |
| 48,000 | 128, 112 |

Take the first P files as complete pairs. At each ordinal in ascending
order visit these files in numeric order and retain the first Q distinct
keys. Sort, flip and sort as in run 005. The available 450 distinct
keys per file on average constrain the lower end of P. Require 75%
hits, strictly more physical rows than hits, a correct ordered digest
including every copy, and a histogram of locations per pack. The number
of returned rows can vary with the chosen IDs. This run checks the
direction of the finding on mixed data. It cannot isolate the cost of
a second copy or a codec.

## Reproduction

Use a clean checkout, .NET 10, Python 3.14 and enough file descriptors
for all packs plus the runtime. Reuse a verified [scale](V1-SCALE.md)
directory where available. Only the retained JSON files are needed
for the audit commands.

```bash
lab=tools/repository-pack-lab
old=docs/research/results/data/REPO-INDEX-005-20261230-004
dotnet build "$lab" -c Release
root=$(mktemp -d)
python3.14 -B "$lab/v1_scale.py" "$root/scale"
python3.14 -B "$lab/v1_stages.py" "$root/stages" --scale "$root/scale" --fanout "$old"
python3.14 -B "$lab/v1_stages.py" "$root/mixed" --scale "$root/scale" --mixed
python3.14 -B "$lab/v1_stages.py" "$root/mixed" --audit
python3.14 -B "$lab/v1_stages.py" "$root/stages" --audit --fanout "$old"
```
