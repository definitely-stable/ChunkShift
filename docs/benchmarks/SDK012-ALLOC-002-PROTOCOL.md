# SDK012-ALLOC-002 — allocation during content integrity verification

Refs #186 and #127. The 4 GiB stream check in `SDK012-ALLOC-001` allocated
over 11 MiB during integrity-only verification. This follow-up concerns the
existing API from [CORE-VERIFY-003](../research/results/CORE-VERIFY-003-EVIDENCE-20261227-002.md)
on Blake3 3.1.0 and SHA-256. It leaves the verification policy, range
geometry, worker count and public API unchanged.

## Hypothesis and decision rule

Retaining a bounded number of range lists for the duration of one call
should reduce allocation in both sequential and parallel verification.
Each worker must finish reading and hashing before a range is reused. The
sequential reader must return its current buffer exactly once, including
if a read fails after a resize.

Adopt reuse if managed bytes fall for both suites on both paths and
verification outcomes, cancellation and ownership checks pass. Investigate
repeatable timing regressions outside run-to-run variation. This is a
local allocation comparison. The cross-platform product decision for
integrity-only verification stays with CORE-VERIFY-003.

## Measurements

Run `IntegrityVerificationBenchmarks` on both revisions in Release on
.NET 10 with at least two available processors. Use one BenchmarkDotNet
launch per case, at least three warm-up and seven measurement iterations,
`--outliers DontRemove` and the JSON exporter. Keep every measurement.
The benchmark generates 128 MiB using the lab PRNG and seed `0x5EED_0186`.
Use an in-memory manifest from the default profile and either a read-only
memory stream or a read-only asynchronous file. Check the original ID,
verification flags and stream position on every pass.

Also repeat the 4 GiB non-seekable package-consumer check on .NET 8 and
10 and compare the evidence bytes. Cover growth, failure, very long
records, multiple workers, truncation and content changes in focused tests.
