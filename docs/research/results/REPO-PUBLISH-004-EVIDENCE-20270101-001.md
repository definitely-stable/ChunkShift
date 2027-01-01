# REPO-PUBLISH-004 · Recovery and byte equality through four generations

**REPO-PUBLISH-004/EVIDENCE-20270101-001** · Refs #11, #145, #146 · **ADOPT** this bounded correctness probe. **DEFER** conclusions about storage at 10M or 100M distinct physical frames.

## Question and decision rule

Can the direct A repository preserve the full physical projection and restore
every byte after append, compaction and loss of the active derived index?
A passing run must complete every phase. Verify every logical position and
frame descriptor, the expected object lengths and every output byte. The
independent decoder must recover the same root, projection and sequence.
A timeout remains incomplete even if an output file is present.

## Workload

[Worker](../../../tools/repository-pack-lab/V1LifecycleRepository.cs) ·
[Independent Python replay](../../../tools/repository-pack-lab/v1_lifecycle_repository.py) ·
[Five run records, all timings, pins and failures](data/REPO-PUBLISH-004-20270101-001/results.json)

Synthetic SHA-256 keys over consecutive little-endian 64-bit integers.
Write real raw Fixed24 frames in packs of at most 50,000. Publish all but
the last pack, append the last and check both the old and new snapshots.
Compact, move the entire active derived index out of reach, rebuild from
retained packs under a fresh index space and scrub. Check the generation
sequence 1 → 2 → 3 → 4, with identical membership roots from 2 onwards.

For each pack sort the distinct keys, resolve every occurrence through
BatchLocate and compare its full physical hit to the original. Read and
verify the payload of each distinct physical frame once. On repeated
lookups replay only the private output buffer of this pack (at most
400,000 bytes). Retain bounded arrays for one block of locations, positions
and keys. Write the actual output file, reopen it, compare all bytes with
the expected integers and hash it. Python independently verifies all file
bytes, pack digests, catalog, segments, retained projection and pins. The
independent decoder supports a maximum of one million physical locations.
These trials use generated keys and explicit membership. They do not
measure CDC throughput, a manifest workload, or repeated media reads.

## Observations

Run suffixes below use `REPO-PUBLISH-004/RUN-20270101-NNN-f3b6a75-linux-x64`.
Times include the C# lifecycle and output comparison. Python verification
is outside that interval. Peak is the reported process working set high
water mark. A shared host and differing repetition counts prevent a speed
comparison between rows.

| NNN | Distinct frames | Lookups | Packs | Rebuilt GIX | Output bytes | Elapsed s | Peak MiB | Result |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| 001 | 10,000 | 1M | 2 | 1 | 8,000,000 | 4.84 | 86.26 | Pilot passed |
| 002 | 100,000 | 10M | 2 | 1 | 80,000,000 | 53.49 | 182.30 | Passed |
| 003 | 10,000 | 100M | 2 | — | — | 90 s limit | — | Incomplete |
| 004 | 10,000 | 100M | 2 | 1 | 800,000,000 | 67.69 | 89.45 | Passed |
| 005 | 1,000,000 | 1M | 20 | 4 | 8,000,000 | 67.34 | 324.74 | Passed |

Run 004 retained the original generated inputs and all correctness
conditions of 003. Its outer time limit was 300 seconds with progress
observations every 10M occurrences. It finished within 90 seconds.
Six negative controls are listed in the data. The largest no-repeat run
spent 9.09 s creating packs, 10.18 s on initial publication, 0.92 s on
append, 1.93 s on compaction, 9.86 s on recovery, 7.71 s scrubbing and
27.28 s restoring. No full 10M or 100M unique-frame lifecycle was run.
The separate [billion-key study](REPO-INDEX-007-EVIDENCE-20270101-001.md)
measures synthetic index coverage only.

## Reproduction

The retained development build used `f3b6a75` with a source overlay.
It includes the batch cursor from `183fb1d` before small-copy tuning.
The JSON records paths, source and binary hashes, runtime and command
lines. These measurements do not establish timings of subsequent tuning.
For a functional rerun on current sources, use a fresh directory per worker.
The following commands build the lab and execute the no-repeat case.
Substitute the two counts from each other row for the repeated cases.

```sh
lab=tools/repository-pack-lab
out=$(mktemp -d)
dotnet build "$lab" -c Release --artifacts-path "$out/build"
dll="$out/build/bin/ChunkShift.Repository.PackLab/release/ChunkShift.Repository.PackLab.dll"
DOTNET_PROCESSOR_COUNT=1 DOTNET_TieredCompilation=0 DOTNET_GCHeapHardLimit=90000000 \
  dotnet "$dll" repo-lifecycle "$out/repo" 1000000 1000000 > "$out/run.json"
python3.14 -B "$lab/v1_lifecycle_repository.py" "$out/repo" "$out/run.json" 1000000 1000000
```
