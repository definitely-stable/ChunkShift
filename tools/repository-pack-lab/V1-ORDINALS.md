# REPO-INDEX-005 · Carry frame ordinals through grouping

Refs #145, #148. Run 007 compares two warm indirect B layouts. Keep
direct A as the addressing baseline and Gap32 as the search plan.
Neither the segment columns nor Fixed24 change. The work list lives
only for the lifetime of a reusable lab probe.

## What changes

All three modes find (query index, segment row) matches, including
every extra location. The output position is the index of a physical
match. After a miss or a duplicate it can differ from the query index.

| Mode | Work list | Resolution |
|---|---|---|
| 0 · direct A | unused | Read coordinates from the segment. |
| 1 · fused B | Int32 output position | Read the frame ordinal by segment row during resolution. |
| 2 · paired B | Int32 frame ordinal, Int32 output position | Read the ordinal while filling the grouped list and consume it sequentially. |

For B, count rows per pack, compute exclusive group ends and visit
each touched pack once in table order. Both loops use the original
matched row and query, look up the ordinal with `PackIndex.At`, compare
the full object key and expected PackId per row and write directly
to the final position. The new list replaces the old one. There is
no diagnostic staging buffer. For sparse batches the same entry
travels with its pack ordinal during sorting.

## Workloads and controls

Replay all 24 cases of [run 005](../../docs/research/results/data/REPO-INDEX-005-20261230-005/results.json)
and all five cases of [run 006](../../docs/research/results/data/REPO-INDEX-005-20261230-006/results.json).
The [stage protocol](V1-STAGES.md) defines the exact requests, order
and six balanced blocks. Each case has one warmup in mode order 012,
then one call per mode in each block. The eight original shapes at
each Q include spread at 1,024 packs. Count it once. The other widths
are 512, 256, 128 and 64. Use both 32,000 and 48,000 queries with
25% misses. The mixed fixture also returns real Raw and zstd copies.

Rebuild each fixture and compare its full physical projection against
the retained scale oracle. Use the independent Python answers and
group histograms already computed for the exact same inputs in runs
005 and 006. Bind both JSON files by SHA-256. Check each ordered
answer, cache state, group counts and LRU order, including warmup.
The 64 MiB charge limit holds every index. Require no new opens,
evictions or bypasses during the trials. Before timing, exercise
108 Gap32 dictionary cases, both work lists with sparse resident-first
and sorted visits, and a small real two-pack fixture with a miss and
a copy at different ordinals (0 and 2). Also exercise sparse alternate
copies on the mixed fixture.

## Timing and memory

Use one Linux x64 Release JIT worker per profile with tiering disabled.
Use separate reusable probes of the same capacity and one query array.
The paired list is rebuilt every call. Record integer Stopwatch ticks for
the full operation, search, grouping (including the ordinal load in
paired B) and resolution with output. No per-pack or per-row timers.
Exclude fixture rebuild, priming, query preparation, probe construction,
buffer reset, projection and verification. Retain every observation.

- Report array bodies from actual element sizes and array lengths. The
  ceiling capacity is Q and the mixed capacity is Q + 6,400 for these
  sizes. Charge capacity even for misses. Position-only costs 4 bytes
  per slot, the pair costs 8. Count matches, output and pack counters
  in both workspaces.
- Measure managed bytes allocated by each B probe constructor, including
  object and array headers. Measure managed allocation separately around
  every warm call with the same per-thread counter outside the clocks.
  The cache-hit path completes synchronously. Reject a thread change.
  These numbers describe a single resolver. The process contains all
  three probes as well as common queries, segment columns and cache.
  Process RSS cannot distinguish these layouts here.

## Interpretation

Pair the two B timings by workload and block. Report the median of
**fused / paired** times, the number of faster paired calls and the
range. Above one favors paired B. Compute post-search time per call.
Use complete batch time for decisions. Summarize the 16 original
cases, eight narrower cases and five mixed cases separately.

Use the earlier directional screen within each case. Require a median
paired total speedup of at least 1.10 and at least five wins out of
six. Apply the same rule with the times reversed for a loss. Otherwise
mark unresolved. This short screen suggests candidates for follow-up,
without selecting a production layout. Require a majority of wins
in each workload family and no losses to justify paying for a larger
list across these workloads. Examine grouping and resolution together
to distinguish a moved cost from a full-batch gain.

## Short replication

After observing substantial dispersion in 007, repeat the complete
schedule once in fresh workers (008). Keep the same binaries, fixtures,
modes, orders, clock boundaries and allocation accounting. Retain all
cases in both runs. Apply the same screen separately. Count a result
as repeated only when the same cell clears the same direction twice.
Do not pool the blocks to rescue a failed comparison. The repeated
run records the first run digest. Use `--repeat-of` for the cross-check.

## Bounded four-byte follow-up (009)

The 007/008 measurements motivate moving both fields into the four
bytes previously reserved for a single output position. Use one fresh
run of the same three-mode schedule. Mode 2 now stores the ordinal in
the high 16 bits and the result position in the low 16 bits of a
transient Int32. Mode 1 remains position-only. Compare within this run.
The two pair widths are in separate runs.

Enable compact grouping only if the capacity including all alternate
locations is at most 65,536 and every pack has at most 65,536 frames.
Select once per probe before timing. Larger counts automatically use
mode 1's list and resolver. Check both conversions, unpack the high
bits with a logical shift and treat every bit pattern as valid. Every
measured case must take the compact path and the two B constructors
must allocate the same number of bytes. Keep the 007 total-time screen
and family rule. Single-run wins need independent confirmation before
selection.

Before timing, check a 5 × 5 grid including indices 32,767, 32,768 and
65,535, reject negative indices and 65,536 in either field, and check a
pack above the frame limit. In the 1M worker resolve real all-hit
batches of 65,536 and 65,537 keys against A and verify the fallback.
Check both sparse and dense alternate positions with the compact path.
No persisted bytes change.

## Reproduction

Use a clean checkout, .NET 10, Python 3.14 and enough file descriptors
for all 1,024 packs plus runtime overhead. Reuse an existing verified
[scale directory](V1-SCALE.md) to keep the run short. The audit needs
only the retained files in the checkout.

```bash
lab=tools/repository-pack-lab
dotnet build "$lab" -c Release
root=$(mktemp -d)
python3.14 -B "$lab/v1_scale.py" "$root/scale"
python3.14 -B "$lab/v1_ordinals.py" "$root/ordinals" --scale "$root/scale"
python3.14 -B "$lab/v1_ordinals.py" "$root/ordinals" --audit
python3.14 -B "$lab/v1_ordinals.py" "$root/repeat" --scale "$root/scale" --repeat-of "$root/ordinals"
python3.14 -B "$lab/v1_ordinals.py" "$root/repeat" --audit --repeat-of "$root/ordinals"
python3.14 -B "$lab/v1_ordinals.py" "$root/compact" --scale "$root/scale" --compact
python3.14 -B "$lab/v1_ordinals.py" "$root/compact" --audit
```
