# REPO-REMOTE-001 · local regular files

Issue [#148 E1](https://github.com/definitely-stable/ChunkShift/issues/148) asks whether .NET 10
scatter/gather reduces IO and copying in a bounded reconstruction window. This standalone
experiment uses the existing verification lab friend assembly name in its own output directory.
It adds no shipping API, solution project, format rule or dispatch policy.

## Frozen protocol

* Require identical frame verification, exact logical bytes, matched physical coverage within
  each plan and successful controls. Any mismatch invalidates that run. Preserve all samples,
  including outliers. Observe data system calls separately from timings.
* Test whether scatter reduces calls versus individual destinations at equal physical coverage,
  whether it reduces them versus a contiguous buffer and whether gather can remove an explicit
  reorder copy without extra data calls. Evaluate offset writes separately from gather.
* This short experiment cannot select a production path. Defer a default change until Windows
  and Linux measurements on representative media show repeatable gains over a coalesced window
  at equal coverage, verification, queue limits and memory budgets. Require both tails and
  central tendency, native call evidence on each platform and full recovery/cancellation tests.
  A faster unverified path or an IO reduction obtained by dropping coverage is ineligible.

## Reproduce

From the repository root with its pinned SDK and the .NET 10 runtime, run the following
commands in Bash or PowerShell 7. Set `DOTNET_PROCESSOR_COUNT=1` and
`DOTNET_TieredCompilation=0` for the worker. On the local Linux calibration machine also
prefix each worker invocation with `taskset -c 4`. Hosted runners need no CPU 4 assumption.

```text
dotnet build tools/repository-local-ranges -c Release -f net10.0 -m:1 --disable-build-servers
dotnet tools/repository-local-ranges/bin/Release/net10.0/ChunkShift.Repository.VerificationLab.dll check > local-ranges-check.json
dotnet tools/repository-local-ranges/bin/Release/net10.0/ChunkShift.Repository.VerificationLab.dll sample > local-ranges-sample.json
python tools/repository-local-ranges/verify.py local-ranges-check.json local-ranges-sample.json
```

All commands must exit zero. The worker emits one JSON object per command. Python 3.10+
validates the fixture fingerprint, independently constructs the logical output and checks ranges,
counts and sample shape. Preserve both JSON files with the checkout SHA, dirty state, UTC start,
SDK, platform and CPU. Use CI for conformance and smoke diagnostics only.

For a separate Linux control pass, run from the root with the same worker environment.

```sh
dll=tools/repository-local-ranges/bin/Release/net10.0/ChunkShift.Repository.VerificationLab.dll
taskset -c 4 strace -f -qq -yy -s 1 -e trace=read,readv,pread64,preadv,preadv2,write,writev,pwrite64,pwritev,pwritev2 -o syscalls.log dotnet "$dll" trace > trace.json
python3 tools/repository-local-ranges/verify.py trace.json
python3 tools/repository-local-ranges/syscalls.py trace.json syscalls.log > syscalls.json
```

The trace pass runs each lane once, using dedicated copies of the same pack to identify input
handles. The parser sums successful data syscall returns by file and direction, checks the byte
totals and excludes input setup and output readback. Metadata calls such as open, length checks
and close are outside this metric. No trace-pass timings are reported. On Windows capture native
file IO separately, for example via ETW. A managed call count alone cannot identify native operations.

## Workload and accounting

* `Fixture.cs` uses production PackWriter, a physical SHA-256 Fixed24 Raw pack, full rebuild of
  direct A, catalog validation, sorted BatchLocate, frame budgets, ChunkSlice, FetchWindow and
  its range planner. The lab pins a catalog identifier for the fixture. No repository publication,
  proof-based remote reads, decompression or cache reuse participate.
* Each plan requests 24 distinct 8 KiB frames in permuted logical order with two repeats, a
  137-byte prefix trim and 89-byte suffix trim. The 55-frame pack contains 24 dense frames,
  then eight groups of three separated by seven real unrequested 4 KiB frames. Dense reads
  one 192 KiB extent. Gapped reads one 220 KiB extent. Islands requests the same logical
  output as gapped via eight separate 24 KiB extents. The 28 KiB difference is physical transfer.
* One RandomAccess vector covers one **contiguous file interval** starting at a single offset.
  Every included gap has a destination buffer, including for individual reads. The contiguous
  baseline uses one buffer per extent. Exact-read loops advance over partial vectors and stop on
  zero progress. The timed input stage allocates buffers, reads, checks file length before and
  after, copies every transferred byte to private range images and verifies complete Raw frames
  by CRC32C, size and logical digest before constructing ordered and physical output views.
  Gaps are discarded. The byte oracle compares every extent including gaps and every logical
  slice outside timing. Only selected frames receive per-read integrity verification.
* Output timings start from one independently checked window for that plan. Ordered FileStream
  writes one slice at a time in target order with managed buffering disabled. Offset uses
  RandomAccess at disjoint logical positions in physical frame order. Gather writes one ordered
  vector at zero. Assemble explicitly copies the verified slices into one contiguous array,
  then performs one ordered write. Each iteration starts with an empty private file. The
  worker compares final length and bytes after every attempt. No durability or atomic commit
  properties are inferred from staged writes.
* Sync and async use one outstanding operation. Async4 dispatches batches of up to four only
  for independent positions. Peak counts outstanding application calls including awaits.
  Device queue depth, internal runtime and kernel copies are unobserved. Copy counts include
  explicit payload copies in the timed stage. GC.GetTotalAllocatedBytes(true) and
  Environment.CpuUsage.TotalTime are process-wide. Peak working set includes setup and validation.
* Each stage is measured separately. Handles, plans, file creation/truncation, readback,
  verification of the benchmark oracle and cleanup are outside the timed interval. After two
  warmup rounds each plan runs 21 measured rounds, reversing lane order on odd rounds and
  rotating the starting slot after each pair. JSON includes raw stopwatch ticks, process CPU
  in 100 ns units, allocated bytes, API call count, peak in flight, copy count and copied bytes.
  Use nearest-rank p50 and p95. Short samples are sensitive to CPU clock resolution, GC,
  thread scheduling, cache state and the surrounding workload.
* `check` exercises the entire matrix plus 38 controls including real short reads followed
  by EOF, vector suffixes at and within boundaries, invalid logical coverage, truncated files,
  CRC failure in a trimmed region, correct CRC with a substituted key and cancellation before
  reads and writes. This is a regular-file lab with fixed cardinalities and private scratch.
  It does not expose a caller-controlled benchmark service.
