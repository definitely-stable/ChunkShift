# REPO-INDEX-005 · BatchLocate crossover

Refs #145 and #148. Short resident lookup diagnostic following
[run 001](V1-BATCH.md). Leave the original 1:32 control reproducible.
Keep the direct A baseline, Fixed24, the index contract and the
[earlier A/B](V1-LOCATIONS.md) and [cache](V1-CACHE.md) controls.

## Question

Where do the two search kernels exchange places? Does a wider first
step help? Force the following plans in array order on the same input.

0. Merge from row zero through the last requested key.
1. Gallop from the previous cursor with strides 1, 2, 4, … then take
   the lower bound inside the last bracket.
2. Gallop8 uses strides 8, 16, 32, … with the same lower bound. Eight
   covers 256 bytes of exact keys and skips the first three small
   probes on large gaps. It can cost more on adjacent hits. Keep
   stride one for sparse alternate parents in both gallops.

Compare full 32-byte IDs in a single suite. Preserve all locations in
order. Keep the point control on binary search. Repeat the 105 synthetic
dictionary checks for all three plans and the historical dispatcher.
For Q > 1, the historical 1:32 policy selects plan 1 at Q ≤ floor(N/32)
and plan 0 above. Use its selected forced-plan time as a **proxy**.
The dispatch branch itself is outside that comparison.

## Input and cache controls

Use the verified [ceiling fixture](V1-SCALE.md), 1,000,000 distinct
SHA-256 keys, 1,024 packs. Include every file in selection. Visit
physical frame ordinals in increasing order and files in numeric order
within each round. Ignore missing ordinals in shorter files. Take the
first Q matching candidates for each shape.

- Spread accepts every key.
- Tail selects first byte ≥224, a single interval at the upper end.
- Bands selects first byte divisible by eight, 32 separated intervals.

Use Q = 10,000, 16,000, 24,000, 31,250, 31,251, 40,000, 48,000 and
64,000. Sort by ID, toggle the last bit at positions 3, 7, …, sort
again. Verify uniqueness, Q − floor(Q/4) hits, the complete ordered
E3 answer projection and pack footprint against independent Python
generation and decoding. The 25% miss design has no copies at this
scale. The shapes model locality in **sorted key order** only.

Measure A with direct coordinates and B with the same byte-bounded LRU
as run 001. Prime every index in pack ordinal order with a 64 MiB charge
limit before measurement. Check that grouping always uses counting
sort, that each touched pack gets one warm visit, that all plans leave
the same LRU order per batch, and that no timed call opens or evicts
an index. Replay the final cache state from independent pack sets.
The larger budget isolates the warm search and grouping cost across
the full pack set. It does not measure constrained-cache admission.
Both coordinate columns and the cache coexist in this lab process.
No RSS, cold I/O or cross-run timing comparisons.

## Timing and decision rule

One Linux x64 Release JIT process with tiering disabled, serially
running spread, tail and bands, increasing Q, direct then warm.
Reuse per-plan scratch, clear the answer outside each timer and check
the complete projection after every call, including warmup. Time
lookup, grouping and resolution where applicable, and result writes.
Exclude all preparation, sorting, validation, initial fill and disposal.

Warm each plan once per cell. Retain one call per plan in each of six
blocks, using orders 012, 210, 120, 021, 201 and 102. This balances
first, second and third positions. Each timing array is indexed by
plan then block and expressed in microseconds. Report median paired
ratios of control time to candidate time by mode. A direction clears
the exploratory screen at a size only if **both** A and warm B have
median ratio ≥1.10 and at least five wins in six blocks. Apply the same
test with the roles reversed for a loss. Otherwise mark unresolved.
A crossover needs support in opposite directions. Report a bound when
only one direction clears. Do not fit a global threshold to one shape.

Reject any mismatched projection, order, cache accounting, edge check
or incomplete block. Keep all timing observations including outliers.
Screen gallop against merge and gallop8 against the 1:32 proxy. Inspect
gallop8 against each forced kernel separately before recommending it.
These are lab comparisons on nested candidate prefixes in a shared VM. Final queries
can differ at many positions after sorting and flipping. A single
series cannot qualify a production threshold, tails or performance on
larger, compressed or file-backed segments.

## Reproduction

Use a private scale directory, .NET 10 and Python 3.14 as in run 001.
The warm cache requires enough file descriptors for 1,024 leases and
the worker itself. The audit needs only the retained JSON.

```bash
lab=tools/repository-pack-lab
dotnet build "$lab" -c Release
root=$(mktemp -d)
python3.14 -B "$lab/v1_scale.py" "$root/scale"
python3.14 -B "$lab/v1_threshold.py" "$root/threshold" --scale "$root/scale"
python3.14 -B "$lab/v1_threshold.py" "$root/threshold" --audit
```

## Follow-up with a bounded scan (run 003)

Run 002 motivates a separate test of the dense fallback. Compare the
actual 1:32 dispatcher (Sparse32, plan 0) to Gap32 (plan 1). Both use
binary search for one key and the original gallop for sparse batches.
Above the cutoff Gap32 walks up to 32 entries per query. When they all
precede the target, gallop from the first unexamined entry. Resume after
a match, with a separate lower bound on alternate parents. Use the same
full-key comparisons and grouping. The limit reuses the 32 keys per
query heuristic as a **local** bound on sequential work.

Use all three shapes at 31,251, 40,000 and 64,000, covering the first
dense size, an intermediate and the high end. Time the dispatcher too.
Use orders 01, 10, 10, 01, 01, 10, one warmup per plan and the same
ratio screen. Require a win in both modes at least twice per localized
shape and no loss on spread to recommend Gap32 for the next lab stage.
Preserve partial and negative results. This is exploratory reuse of
the same keys after inspecting run 002. Recheck the source projection
and bind every answer to run 002 by file digest. Run all 105 boundary
checks for each plan plus three dense Gap32 checks with 31, 32 or 33
skipped rows before the first hit. Retain all other conditions above.

```bash
python3.14 -B "$lab/v1_threshold.py" "$root/gaps" --scale "$root/scale" --gaps "$root/threshold"
python3.14 -B "$lab/v1_threshold.py" "$root/gaps" --audit
```
