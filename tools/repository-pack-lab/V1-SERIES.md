# REPO-PUBLISH-002 · Local admission and L0 rotation

Refs #11, #139 and #145. This short follow-up to
[REPO-PUBLISH-001](V1-PUBLICATION.md) asks whether direct A can retain
full byte authentication, lower the cost of fresh and repeated small
appends, and avoid repeatedly rewriting L1 as small deltas accumulate.

## Frozen comparison

Use an identical PackLab driver. In the control copy replace only
`ChunkShift.Repository.dll` with the one from
`86cdfc55cab22543765cf443119fd3c9970c0f9a`. This is the previous PR head
`64d253a` plus measurement counters and four publication checkpoints.
Verify clean source revisions, embedded commit IDs, driver, control and
source fingerprints. Both workers use the same local publication protocol
and the 16 MiB admission map budget. Use a single permitted logical CPU,
.NET Release JIT with tiering disabled, a 64 MiB image limit per view,
and eight L0 slots. Alternate control first and candidate first for each
input. Start a fresh worker and directory for each arm. Hard-link only
immutable inputs. Give each copy its own ref and lock.

| Case | Initial packs | Initial locations | Stable target rows | Steps |
|---|---:|---:|---:|---:|
| wide | 2,000 | 2,000,000 | 250,000 | 3 |
| spill | 2,200 | 2,200,000 | 250,000 | 3 |
| spread | 128 | 64,000 | 8,000 | 32 |
| local | 128 | 64,000 | 8,000 | 32 |

The new 8-byte table fits up to 2,097,152 locations for eligible packs.
The previous 16-byte table fits 1,048,576. The two large inputs use
the first 2,000 or all 2,200 packs from the same deterministic SHA-256
Raw sequence, 1,000 payloads per pack, numbered from zero in little-endian
Int64. The smaller input is the original mixed Raw/Zstd profile with
6,400 extra copies. The genesis writer scrubs each seed against all packs.
The runner requires the predeclared RootId and CatalogId for every input.
The random index namespace and generation are shared across paired runs.
The seed files can be reused by their exact pins.

Each publication adds a preinstalled two-frame SHA-256 Raw pack. One
frame repeats an all-zero payload in the seed (8 bytes for large,
1,024 bytes for mixed). The other carries the next negative Int64.
For `local` keep only values sharing the first SHA-256 byte with the
repeated key. `spread` uses consecutive negatives. The pack ID is
SHA-256 of `series/{profile}/{i}` in ASCII, counting from zero.
Measure three additional `spill` workers on the candidate with 8, 32
and 64 MiB separately. They test sensitivity to the cutoff and do not
select the default.

## Accounting and controls

- Warm up on another directory, collect garbage and start with no
  accepted parent on the measured writer. Measure each `PublishAsync`
  through acknowledgement. Step one is a fresh writer. OS pages can
  already be cached. Keep the two subsequent steps separate in the raw
  data. Report their median for each large worker.
- Split time at packs ready, index ready, root installed, generation
  installed, ref staged, candidate opened, index admitted, dependencies
  checked, ref swapped and ref synced. Intervals include any intervening
  barriers. The swap interval includes locking and CAS. Only the last
  directory sync and readback are isolated together.
- Within index admission count window opens, header and body reads
  including allocation, SHA-256 and structural parsing. Subtract the hash
  timer from the inclusive read timer. Residual time includes merging,
  coverage, sorting, probes, callbacks and overhead. Direct opens outside
  the layer cursor contribute to that residual. Measure processed GIX
  bytes including repeated opens. New images must always be parsed.
- Record process CPU, cumulative managed allocations per call, RSS,
  process high water and Linux logical character counters. They include
  runtime and cache activity. None measures physical device traffic.
- The independent Python decoder checks the generation chain, root,
  persisted pack and segment bytes, intermediate compactions, overlay and
  final named ref. Small inputs and additions use exact pack-frame coverage.
  Large seed segments remain fixed by digest. Every stable GIX must match
  and retain its exact slot. An inherited descriptor alone never establishes
  data integrity.
- On both 32-step cases time one final explicit compact in a fresh,
  separately warmed process after Python verification. Require an unchanged
  root and a successful full C# scrub outside the timer. Include this
  final maintenance in the sequence comparison. New active GIX bytes
  compare consecutive catalogs. They exclude inactive stages, scratch,
  filesystem overhead and this final flush.
- Retain all valid arms. A pin, coverage, integrity, recovery or limit
  failure disqualifies adoption. Require each large case to improve first
  and repeated time in both orders. For each small case, require less
  total time including the final compact across the two orders, no single
  order more than 15% slower and zero new stable GIX bytes during appends
  where the control rewrites stable data. Require peak RSS at most 1 GiB
  per measured append worker. Otherwise defer. Do not infer percentiles,
  storage latency, power-loss guarantees or performance at 100M or 1B.

## Reproduction

From the repository root at the recorded candidate commit with Python
3.14 and .NET 10 on Linux x64, select a permitted CPU. Use an empty
scratch directory outside the checkouts on the same local filesystem.

```sh
lab=tools/repository-pack-lab
scratch=$(mktemp -d)
cpu=$(python3.14 -c 'import os; print(min(os.sched_getaffinity(0)))')
git worktree add --detach "$scratch/control" 86cdfc55cab22543765cf443119fd3c9970c0f9a
dotnet build "$scratch/control/src/ChunkShift.Repository" -c Release -t:Rebuild
dotnet build "$lab" -c Release -t:Rebuild
dll="$lab/bin/Release/net10.0/ChunkShift.Repository.PackLab.dll"
dotnet "$dll" v1-scale prepare mixed "$scratch/mixed"
dotnet "$dll" v1-scale prepare series "$scratch/series"
for profile in mixed wide spill
do
    source="$scratch/series"
    if [ "$profile" = mixed ]; then source="$scratch/mixed"; fi
    dotnet "$dll" repo-series seed "$profile" "$source" "$scratch/basis-$profile" 3 16 \
        > "$scratch/seed-$profile.json"
done
python3.14 -B "$lab/v1_series.py" "$scratch/run" --seeds "$scratch" \
    --control "$scratch/control" --cpu "$cpu" --sequence 001
python3.14 -B "$lab/v1_series.py" "$scratch/run/results.json" --audit --verify-source
```

Offline audit checks the retained pins, timing and byte accounting,
pair order, consistency across workers and decision. It cannot repeat
reads of deleted files. Omit `--verify-source` on a shallow checkout
without the measured commit.
