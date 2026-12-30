# Additional checks on the reduced package pair

Recorded 2026-12-30 before collecting these comparisons. Refs #153, #154,
#152 and #182. Keep the [first protocol](CORE012-PAIR-PROTOCOL.md), its
runs and every unsuccessful guard intact. This is a separate question about
the package subset. It does not redefine the primary dispatch comparison
at 3.1.0 or reopen the frozen CSM reader decision.

## CORE011-SCAN-002

The initial factorial uses managed Blake3 3.1.0. Its first x64 run showed
a 16 MiB memory benefit for automatic dispatch and missed protected checks
on the old I/O arm. The published dependency floor is 3.0.2. Test that
combination directly. A change in the per-file cost of hashing or the
read schedule can change the total effect.

* Hold the 64 KiB read request, 256 KiB stable-profile buffer, return policy,
  old verification surface, writer A, 3.0.2 and ZstdSharp.Port 0.8.8 fixed.
  Both local pairs include the same pending-file cleanup. Compare the
  scalar reduction with the automatic reduction of **the same commit**.
  Allow differences in the three dispatch sources only, and use distinct
  local version labels. Check all source SHA-256 values before consuming.
* Primary on each supported x64 JIT and TFM is Scan on 16 MiB in memory,
  both suites. For each, the median paired speed must be ≥1.05 and its
  lower interval bound >1.00. Protect wall and process CPU independently
  for 64 MiB Scan, eight 32 MiB scans and 256 MiB Create with BIDX, for
  both suites. Keep 4 KiB below Minimum as a protected negative control.
  Require each cost upper bound ≤1.05. Use ten complete AB/BA process
  pairs per case and the original interval algorithm. Never combine TFMs.
* Keep all ISA settings at process defaults for timing. In separate
  correctness processes verify vector hits by the non-inlined resolver
  on x64, fallback on x64 with AVX2 disabled, and the available ARM64
  path. Compare portable AOT with JIT and, on x64, an explicit AVX2 AOT
  build with the same package graph. NativeAOT evidence records feature
  availability and output. It does not count executed instructions.
  ARM64 has no AVX2 speed hypothesis. Keep the same protected controls.
* Compare the final aggregate with published 0.1.1 separately under
  CORE012-PAIR-001. A local pass alone cannot promote a change. Defer
  missing confirmation and any inconclusive guard. Exclude a change that
  breaks the output, error, ownership or memory contracts.

## CORE011-CSM-004, writer diagnostics

The first tree block on .NET 10 had 2,048 short, nonempty sessions in
2,048 files and a median of 83 Gen2 collections for B with BLAKE3.
These observations satisfy the pre-registered trigger for prototype C.
Retain the complete A/B comparison. Use the same rule and matrix for B/C,
including protected workloads and the allocation and idle budgets.
If a candidate qualifies, rerun it in the selected composition. Retain A
in the absence of a qualified alternative.

For attribution only, isolate the existing encoder in the
[writer harness](../../benchmarks/experiments/core012-writer/README.md)
using the same source snapshots as the full Create comparison. The input
ring and bounded copying output are common. Compare 64 and 65 records at
8,192 sessions, 4,096 at 512 sessions and 1,000,000 at 4 sessions, each
with both suites and both BIDX settings. Check the real writer and the
independent decoder first. Alternate all arms in forward and reverse order
for ten complete blocks and separate processes. Require identical record,
byte, write and block counts, ManifestId and FileDigest at each endpoint.
The median and resampled intervals use whole blocks. Forced collection
precedes timing only in the ready-record harness. Those values cannot
substitute for the natural-idle full-Create measurement.

## Reliability

An incomplete buffered output must be removed after a failed close,
including when the destination did not exist. Preserve the delayed
exception, the destination, input ownership and all strict boundary
checks. Validate the fix alone on both packages. No performance threshold
can waive this invariant. Use the tagged release's previous behavior as a
negative control from a separate process, never as the expected outcome
for a future release.
