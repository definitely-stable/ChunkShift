# REPO-INDEX-003 · Repeated BatchLocate with a byte limit

Refs #145 E3 and #144. This second local experiment keeps
[direct A](V1-LOCATIONS.md) as the baseline. Only the lab changes.
The input is a verified immutable Fixed24 candidate per suite partition.
The cache belongs to one partition, with one serial consumer, for the
duration of a four-request trace. A PackOrdinal cannot identify a pack
across partitions.

## Hypothesis and decision rule

A reused set that fits should require no further metadata opens. A sorted
scan that exceeds the limit can evict a pack before it is reused. Resolving
all groups already resident at batch entry first may reduce this loss.

Reject the run for any wrong source, query result, physical copy, budget,
liveness counter, order or group count. Compare the complete ordered
location projection from every step with direct A and independently with
Python. Replay the pack groups in Python and require the same cache state
after each step. An initial empty-cache open count must equal the number
of distinct packs touched, including alternatives. A group is one cache
access even when it supplies many locations.

Report all valid samples. Compare additional opens and logical metadata
bytes over steps 2–4 at equal budgets. A scheduling change is worth
further study if it reduces both on the repeated wide trace with an
undersized cache. For wall time, report paired ratios to A, their ranges
and the median time per repeat. Do not select a production cache size,
ordering policy or segment layout from this pilot.

## Controls and resource accounting

- **direct** uses full inline coordinates, including CRC and frame
  ordinal. It does not consult the cache.
- **lru** groups by ascending PackOrdinal. Cache hits move entries to
  the most recently used end. Admit on a miss, evicting the oldest
  entries first. The zero-byte control opens one transient index per
  pack group and retains nothing.
- **resident** processes cached groups in PackOrdinal order before
  admitting misses, preserving order within each pass. Both policies
  scatter the complete answer back to the same sorted query order.

Test direct, LRU at zero, LRU then resident at each of 64 KiB, 256 KiB,
1 MiB and LRU at 4 MiB. The last cell fits every tested trace. Reserve
`168 + 64 * frameCount` bytes before opening a cacheable pack. This
includes the exact header, tail, wire index and inverse arrays. Check
against PackIndex.MetadataBytes and set the per-open metadata cap to
the reserved charge. If the single index exceeds the budget, serve the
group through one temporary index without disturbing resident entries.
A separate untimed check exercises exact fit, a one-byte shortfall and,
for the variable-size set, oversize bypass with a resident entry.

The byte budget covers retained **array contents**. Live metadata may
add one bypassed index. Snapshot counters include the separate peak
for this case, retained bytes, open sources at peak, total evictions,
opens, bypasses, hits and order from least to most recently used.
One unbuffered FileStream belongs to each live index. Dispose it upon
eviction, bypass completion, failed admission or trace teardown.
Index bytes count logical ranges of the structural reader, 168 + 60N
per open, excluding the inverse. This study uses positional file reads
on a primed local filesystem. The first study used mapped views. Make
timing comparisons only within the new run.

These counters exclude runtime objects, file handles, OS cache, GC
garbage, the common pack table, segment columns and preallocated
query/output/grouping scratch. They do not measure process RSS.
Both column sets coexist. All checks use stable private inputs, with
no inferred membership, concurrent replacement, network or payload I/O
inside lookup.

## Frozen traces and sampling

Reuse the [scale fixtures](V1-SCALE.md) in the order blake, mixed and
ceiling. Use a fresh Linux x64 Release JIT process per profile with
tiering off. In each window select the first 1,000 distinct logical keys
in frame ordinal then numeric fixture file order. Follow the first
study's full-key sort, last-bit flip at every fourth position and resort.
Require 750 hits. Keep both Raw and zstd locations of shared objects.

| Trace | Window of fixture files for four successive requests |
|---|---|
| repeat | 8 packs, starts at base each time |
| slide | 8 packs, starts at base plus 0, 2, 4, 0 |
| wide | Same 64 packs each time, 16 for blake |

Base is 572 for ceiling and zero otherwise. Wide starts at 544 for
ceiling and zero otherwise. This straddles the change from 977 to 976
frames per pack. Real lookup uses PackId byte order, independently of
fixture filenames.

The nine cells above run once as warmup then in four blocks. Use listed
order, reversed order, a left rotation of four places, then the reverse
of that rotation. Start each cell empty. Measure four individual batches
including sorted merge, grouping where needed, scheduling, eviction,
metadata opens and answer materialization. Clear buffers before each
timer. Digesting, cross-checks, cache construction and final disposal
are outside. Results separate initial fills and the next three batches.
One repeat sample is the mean of those three times within a block.
Record all times in microseconds. Exclude only development trials
and the warmup. No tail or device-cold claims.

## Reproduction

From a clean checkout with .NET 10 and Python 3.14, supply the existing
unmodified scale directory or generate it with the linked protocol.
Use a fresh destination outside the checkout.

```bash
lab=tools/repository-pack-lab
dotnet build "$lab" -c Release
python3.14 -B "$lab/v1_cache.py" "$root/cache" --scale "$root/scale"
python3.14 -B "$lab/v1_cache.py" --audit "$root/cache"
```

The audit checks recorded data and replays the LRU states without the
generated pack files. Regeneration additionally verifies all source
files, query keys, groups and projections with the independent decoder.
