# SDK012-ALLOC-001 — allocation checks for 0.1.2 development

Refs #7, #127 and #144. The starting point is `4a7ffea36137`. Both sides of
the implementation comparison use managed Blake3 3.1.0 and ZstdSharp.Port
0.9.1. An additional control with 3.0.4 and 0.8.8 on the same starting source
separates package changes from changes to ChunkShift.

## Hypothesis and decision rule

Reusing bounded scratch storage during CSP application and a digest within a
single raw pack should reduce managed allocation without changing what bytes
are accepted or published. A synchronous dictionary decode should avoid a
copy of the dictionary on each frame. Keep the changes only if allocation
falls on the affected workloads, one-shot BLAKE3 remains allocation-free
after warm-up and all applicable semantic checks pass. Investigate consistent
slowdowns outside run-to-run variation before adoption. Treat timings on a
shared host as local observations. No encoder policy changes are in scope.

## Workloads

- Run the benchmark solution in Release on .NET 10. Use BenchmarkDotNet
  `micro` with `MemoryDiagnoser`, one launch, at least three warm-up and
  seven measurement iterations. Record all results, including outliers.
  Use the existing `HashSuiteBenchmarks.Blake3`, single-frame decode with
  and without a dictionary, and complete default BLAKE3 patch application
  for raw, plain zstd and dictionary payloads. Validate the output outside
  the timed run. Application includes file publication.
- Use `tools/repository-ingest-lab` mode B with a 16 MiB pack target,
  32 MiB of deterministic unique input, both suites, and seven fresh processes
  per suite and version. Compare allocation to readiness, layout hashes,
  byte counts and restored SHA-256. Include the harness's rebuild checks.
- Verify the unchanged CSM/CSP vectors, independent frame decoding, public
  package dependencies, JIT and NativeAOT consumers. Do not extrapolate a
  local x64 run to other platforms.
