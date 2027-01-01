# REPO-INDEX-005 · Dense BatchLocate within and across prefixes

Refs #145, #148. Run 004 compares three search plans on new requests.
Retain direct A as the addressing baseline and warm indirect B as a
sensitivity check. The [earlier controls](V1-THRESHOLD.md) and Fixed24
stay available. This is a lab comparison on a single resident sorted
segment. No default, file format or membership policy changes.

## Search plans in timing-array order

0. Gap32 uses the same dispatch as run 003. Above 31,250 requests for
   this segment it scans at most 32 preceding rows per query, then
   gallops and refines the lower bound inside the last bracket.
1. LowerBound starts a merge at the first key greater than or equal to
   the first in-suite request, found with one binary search. Later
   requests scan sequentially, including any gaps.
2. Fanout8 builds 256 cumulative counts on the first byte of sorted
   **distinct** IDs, using binary searches and an implicit initial zero.
   On a prefix change, start at that bucket's first row. Scan only up
   to its exclusive end. This skips prefixes with no requests, while
   gaps inside a bucket still cost sequential work. Charge 1,024 bytes
   of array data per segment. Measure six warm builds and managed bytes
   allocated per build, including array overhead, after one warmup. Keep
   one directory in the worker and exclude building it from query time.

All three check the suite and full 32-byte key and take the first equal
parent for additional copies. A single query retains binary search.
Check the full answer digest with an independent Python decoder and
verify every cumulative count by histogram. Also check 105 synthetic
dictionary batches per plan, three Gap32 boundaries and five prefix
batches per plan with empty buckets, endpoints 0 and 255, wrong suites,
last-byte differences and multiple copies.

## Held-out requests

Use the verified [ceiling fixture](V1-SCALE.md), 1M distinct SHA-256
IDs in 1,024 packs. All earlier threshold selections ended by ordinal
501. Use only ordinals present in every file. For each ordinal in
ascending order take numbered files in permutation
`(origin + 405 * step) mod 1024` for step 0 through 1023.

| Q | Ordinals inclusive | Origin | Shape order | Mode order |
|---:|---|---:|---|---|
| 32,000 | 544–735 | 137 | forward | A then B |
| 48,000 | 736–975 | 701 | reverse | B then A |

Take the first Q matching candidates for each shape. Sort by ID, toggle
the last bit at positions 3, 7, …, then sort again. Let b and c denote
the first and second bytes. All intervals below are inclusive.

| Shape | Condition | Intended coverage |
|---|---|---|
| head | b in 0–63 | first quarter |
| middle | b in 96–159 | middle quarter |
| high | b in 192–255 | last quarter |
| edges | b in 0–31 or 224–255 | two separated intervals |
| eight | b mod 32 in 12–19 | eight intervals |
| stripes | b mod 8 in 3–4 | 32 intervals |
| islands | c in 96–159 | middle quarter of every prefix |
| spread | all | full-range control |

The windows separate the two sizes. Shapes at one size can share keys.
Use within-cell comparisons. Changing Q changes the source window and
order, too. Require distinct requests, 75% hits, no copies in this
fixture, and visits to all 1,024 packs. Use the same fully primed
64 MiB charge limit as run 003. Keep grouping, scatter and LRU checks.

## Timing and interpretation

One Linux x64 Release JIT worker with tiering off. For each mode warm
each plan once, then take one full call per plan in each order 012,
210, 120, 021, 201 and 102. Reset and validate outside the timer. Record
the inclusive total and an intermediate timestamp just after finding
matching rows. Subtract **per call** for the residual time, covering
coordinate reads and output, plus grouping and cache visits in B.
No fixture building, query sorting, cache priming, digest calculation
or payload reads in the timing. Retain every observation in microseconds.

Report all three pairwise comparisons. Use the [run 002 screen](V1-THRESHOLD.md)
on total time. Require a median paired control/candidate ratio ≥1.10
and at least five wins in six blocks in **both** A and B. Apply it in
reverse for a loss. Otherwise mark unresolved. Treat the split as
diagnostic. Advance a replacement for Gap32 only if it clears the
screen at both sizes for at least one contiguous and one separated
shape and has no confirmed losses in any shape. A shape-specific win
can motivate a follow-up without selecting a dispatcher. Preserve all
negative results and reject wrong projections, cache changes, bad
directories or incomplete samples.

## Reproduction

Use a clean checkout, .NET 10, Python 3.14 and enough file descriptors
for 1,024 simultaneous data files plus runtime overhead. An existing
private scale directory can be reused. The audit needs only the JSON.

```bash
lab=tools/repository-pack-lab
dotnet build "$lab" -c Release
root=$(mktemp -d)
python3.14 -B "$lab/v1_scale.py" "$root/scale"
python3.14 -B "$lab/v1_fanout.py" "$root/fanout" --scale "$root/scale"
python3.14 -B "$lab/v1_fanout.py" "$root/fanout" --audit
```
