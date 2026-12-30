# CORE-VERIFY-004 · integrity resource counters

This diagnostic build measures the #186 implementation's worker leases and range
descriptors. Keep it outside the solution and package builds. The only Core
changes in the measurement copy come from `observe.patch`. The patch records
final range sizes, samples actual channel depth and caps workers for separate
diagnostic runs. No new public entry point is involved. Use uninstrumented
packages for timing.

## Reproduce

Run inside a disposable checkout of `41f1d26` for the original counter study.
The later fix to error precedence during cancellation changed the verifier.
Use the uninstrumented post-fix package for the separate consumer check.
The verifier before instrumentation has LF SHA-256
`57f33faae13e8f4112358aa95a53ed059e52a55098ab9333d42ee6af48dac190`.
Use a fresh output directory and a new RunId per process. The project keeps
the existing internal benchmark assembly name for internal API access.

```bash
set -euo pipefail
d=benchmarks/experiments/core012-verify
git apply --check "$d/observe.patch"
git apply "$d/observe.patch"
cp "$d/VerifyCounters.csproj.in" "$d/VerifyCounters.csproj"
dotnet restore "$d"
dotnet build "$d" -c Release --no-restore
dll="$d/bin/Release/net10.0/ChunkShift.Benchmarks.dll"
inputs=$(mktemp -d)
dotnet "$dll" prepare "$inputs"
sha256sum "$inputs"/*
dotnet "$dll" "$inputs" cdc 1 4 "$RUN_ID"
```

Preparation writes a 64 MiB file by repeating one deterministic 1 MiB block
(xorshift32 from `0x01200186`), a standard BLAKE3 manifest (`cdc`) and a dense
one with 1024-byte slices (`dense`). Strict verification must accept the first
and flag Content on the second. Both must pass the public integrity-only API
with ContentBoundariesVerified false. Each execution rehashes the inputs
before collecting counters. It uses distinct read-only streams on the same
file, independent positions and a separate manifest stream per operation.
The input is synthetic and pre-read.

The last four arguments are input kind, operation count K (1/4/16/64), worker
limit W (0/1/2/4) and RunId. W=0 selects the normal sequential path with a
FileStream subclass. W=1 uses positional I/O with one worker. W=2/4 use the
same code with more workers. Run on a machine with at least four logical CPUs
and enough memory. A 64 × 4 run can request 1 GiB of content arrays plus
descriptors and runtime memory. Start with K=1 and K=4.

## Interpretation

- One process starts K tasks from the same gate. PeakOperations reports the
  actual overlap. Each valid operation must finish at EOF with the expected
  logical and physical identities. Every issued array identity must be
  returned exactly once. Counters aggregate shared-pool requests and actual
  array lengths across those operations. They include the sequential EOF probe.
- FinalCapacities counts the final List capacity of each queued or processed
  range. FinalSlotBytes sums their element bytes, excluding list and array
  headers, intermediate growth and other allocations. With valid inputs each
  range is observed once. Checked record and byte sums catch missing ranges.
- ObservedMaxDepth is the largest observed per-channel count just after a
  write request. A concurrent reader can lower it before observation. The
  configured bound is QueueLimit. W=0 has no channel.
- Snapshots report working set, process high water, managed memory, process
  allocations and collection counts. LastGcLoh is the LOH size after the
  most recent GC. All include instrumentation. A 1000 ms idle observation
  precedes forced collections. StillReachableBytes counts unique rented
  arrays alive through weak references after those collections. Retention
  may reflect other roots in addition to the pool. These counters do not
  establish a release-grade performance result.

## Controlled overlap

The ordinary run only launches concurrent tasks. Measure the constructed
worst case separately by applying `git apply "$d/barrier.patch"` and rebuilding
the harness. This second patch changes only the diagnostic streams. It
postpones a manifest refill (or the sequential content read) until K × W
working buffers are concurrently checked out, with one per operation for W=0.
The fixture has a CORE that fits the first read-ahead buffer and a CBLK that
requires a refill. The barrier has a one-minute timeout. A run must reach K
overlapping operations and the target number of leases. The output carries
`SynchronizeLeases=true`. These rows test a bound, not a typical service load.
