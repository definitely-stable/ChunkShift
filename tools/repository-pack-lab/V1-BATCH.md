# REPO-INDEX-005 · Sparse BatchLocate protocol

Refs #145. This is the first in-memory lookup comparison for the
[#145/#148 research sequence](../../docs/research/REPOSITORY-SIMILARITY-SYSTEMS-ROADMAP-20261205.md).
Use the exact experimental columns from [E3](V1-LOCATIONS.md), the
[byte-limited cache](V1-CACHE.md) and the Fixed24 candidate. No persisted
index, production policy, scheduling or format decision is implied.

## Question and rule

Can a small, sorted request skip unused keys in a large resident
partition without changing any answer or cache visit? Keep direct A as
the baseline. Compare the original merge and adaptive lookup **within**
direct A and within indirect B. Record cold metadata separately.

Before timing, fix the sparse rule at **at least 32 segment keys per
requested key**, with at least two queries. This conservative heuristic
keeps sequential access for dense requests. The threshold is provisional.
For sparse requests move forward exponentially from the previous cursor
then take the first value greater than or equal to the target in that
bracket. Apply the same lower bound to the sparse parents. Compare full
keys even after a jump. Sorting and making the input unique belong to the
caller. A single key keeps the existing binary search.

Indirect B also sorts only matching (pack, output position) pairs if
there are at least 32 packs per returned location. Otherwise retain
counting sort. Visit each touched pack once in ascending ordinal order,
scatter all results back, and retain every copy. Pair sorting, when
used, is part of the measured B change. A does not group by pack.
The previous `v1-locations` and `v1-cache` experiments explicitly use
the original merge and grouping. Both controls in this study use the
same result capacity bound. For Q distinct requests, E extra locations,
M maximum extras per key and L total locations, provision at most
`min(L, Q + min(E, Q*M))` slots. Scratch setup is outside the timer.

- Reject the run for any wrong key, lost or reordered copy, incorrect
  cache state, source mismatch or failed boundary check.
- Keep the adaptive path in the lab if the paired median time is lower
  at 8, 32, 128 and 1,000 queries for **both** A and warm B at one million
  entries. Report every case, including losses, point and dense controls.
  No requirement to improve a file-bound open or a fallback control.
  No change to production defaults. Defer I/O scheduling and layout.
- Measure one batch at a time. Report the four block averages, median
  and range where relevant, and paired speedup as original time over
  adaptive time within each block. Values above one favor adaptive.
  Treat tiny single-call times and ratios between unchanged paths as
  noise controls. Do not infer tails, throughput of a whole restore or
  a precise crossover from this short run.

## Workloads

Use the [scale fixtures](V1-SCALE.md) on a primed local filesystem.
Run blake, mixed and ceiling serially with one fresh Linux x64 Release
JIT worker per profile and tiering disabled. No other lab job runs
concurrently. Use 16, 64 and 64 numbered files respectively for query
selection, starting at file 544 for ceiling and zero for the others.
Search the entire verified partition, including all 1,024 ceiling packs.

For Q in 1, 2, 8, 32, 128, 1,000 and 10,000 (omit 10,000 for blake),
take the first Q distinct keys ordered by frame ordinal then file
number. Sort by all 32 bytes, flip the last bit at positions 3, 7, ...
and sort again. Also test 128 hits and 128 last-bit misses. The 1,000-key
case reproduces the previous wide trace. The independent Python decoder
regenerates the logical keys, verifies each file once and computes every
ordered result and touched pack set. Reuse E3's full answer digest.

Test 105 additional synthetic batches per worker against a dictionary
of expected copies, including empty input, long common prefixes, outside
keys, a foreign suite, seven copies, clustered and dispersed keys, and
both sides of the dispatch threshold. Separately test a multiframe
group in pack zero and a preloaded second pack in both visit orders.

## Sampling and reproduction

A uses direct coordinates. B uses the same 4 MiB LRU budget and the
same unbuffered positional reader in every case. Warm B is primed once
and must open zero additional indexes on every timed query. For 32
and 1,000 requests also measure an initially empty B with a fresh cache
per invocation. Account for opens, logical bytes and retained memory.
Check all cache signatures against a Python replay outside the timer.

After one untimed invocation per algorithm and mode, alternate which
algorithm runs first in the order original, adaptive, adaptive, original.
Take four full calls per algorithm per block for direct and warm B, one
for empty B. Time selection, exact location, any grouping, metadata
access and output writes. Clear the scratch answers before each call and
verify the complete projected answer after it. Exclude fixture preparation,
column construction, query generation, validation, final disposal, warmup
and development pilots. Retain all measured blocks in microseconds.

Use .NET 10 and Python 3.14. Reuse a private directory from the scale
protocol or regenerate it before the comparison. Run from the repo root.

```bash
lab=tools/repository-pack-lab
dotnet build "$lab" -c Release
root=$(mktemp -d)
python3.14 -B "$lab/v1_scale.py" "$root/scale"
python3.14 -B "$lab/v1_batch.py" "$root/batch" --scale "$root/scale"
python3.14 -B "$lab/v1_batch.py" "$root/batch" --audit
```

The audit alone checks retained output, dispatch, shape, batch
projections and state transitions without opening any generated packs.
