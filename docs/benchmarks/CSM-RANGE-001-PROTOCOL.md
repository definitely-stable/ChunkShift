# CSM-RANGE-001 · Logical interval resolution

[Issue #134](https://github.com/definitely-stable/ChunkShift/issues/134) ·
[Contract](../architecture/CSM-LOGICAL-RANGES-134.md) ·
[Worker](../../benchmarks/ChunkShift.Benchmarks/CsmRangeHarness.cs)

## Questions

What does a complete streaming request cost compared with a repeated
seek on a verified BIDX? What must a client pay before it can reuse an index?
How do position, interval size and the number of logical occurrences affect
the work? The measurements isolate CSM planning. They exclude chunk retrieval,
compression, remote transport and application staging.

## Method

Generate a valid indexed CSM in a private temporary file, with zero-based
4,096-byte chunk occurrences. The 8,192 cyclic IDs are SHA-256 digests of
deterministic pseudorandom 4 KiB payloads (seed 134). This is a synthetic
metadata workload on an unregistered profile. The exact logical sequence
contains many repetitions. It is not a measurement of CDC or payload scale.

Warm up using a separate 10,000-entry CSM. Measure preparation once, then
run the two algorithms against the same representation. Time each through
the last validation and delivery, recording time to the first callback
separately. Include the same per-slice checks in both cases. Vary length
between one byte and 8 MiB. Place intervals near byte zero, in the middle
and ending at EOF. Reverse algorithm order on alternating rounds. The
first indexed lookup includes initial allocation of the session block
buffer. Record the first observation even when it is slow.

- Verify every ordinal, absolute offset, ID, suite, chunk length, relative
  offset and slice length against the generator's formula. Demand exact
  byte coverage. A forward result also requires the same ManifestId and
  full read length. Check the indexed block count against the intersection
  with independently determined block boundaries.
- Count calls and bytes actually returned by the source to the CSM reader. File
  system read-ahead and physical disk traffic are outside this metric.
  Count decoded CBLKs separately. A full forward pass reads all of them.
- Use process-wide cumulative managed allocation deltas for each operation.
  Report peak working set for the whole worker process, including warm-up,
  fixture generation and both algorithms. Never use that high-water mark to
  infer the live memory of one operation.
- Keep small exploratory runs separate from release qualification. No
  speedup threshold. Report all runs, observation counts, interference
  and any larger-scale projection separately from observations.

## Reproduction on Linux

Use the repository SDK, a local temporary directory with enough free space
and a fresh process per size. The worker requests exclusive access, creates
a new random file and deletes it on close. It accepts 10,000, 1,000,000
and 100,000,000 entries and one through five rounds. Add the final
argument `indexed` to time one complete admission and only the BIDX
queries on the generated CSM. The warm-up always exercises both paths.
Use this mode at 100M to avoid six extra full scans. No forward latency
or allocation figure is reported for that scale.

```bash
project=benchmarks/ChunkShift.Benchmarks
dotnet build "$project" -c Release
worker="$project/bin/Release/net10.0/ChunkShift.Benchmarks.dll"
export DOTNET_TieredCompilation=0 DOTNET_PROCESSOR_COUNT=1
dotnet "$worker" csm-range 10000 1 > smoke.json
dotnet "$worker" csm-range 1000000 3 > million.json
dotnet "$worker" csm-range 100000000 1 indexed > hundred-million.json
```

At 100 million entries, allow at least 3.61 GB of free space for the CSM
alone. The 1 billion projection uses format arithmetic and the operational
BIDX cap. It does not extrapolate throughput or process memory.
