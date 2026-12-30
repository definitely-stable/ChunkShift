# Raw buffer return in sequential and positional verification

Additional diagnostic for CORE011-SCAN-005, #153 and #186. Registered
2026-12-30 after observing the 3.1.0 scanner screen and the first worker
counts. This extends coverage to verification and to the smaller scanner
used with managed 3.0.2. It leaves the original comparisons and decision
rules unchanged.

## Inputs and boundaries

Use three disposable source snapshots of the same revision. Include
the corrected engineering integrity implementation, the pending-file
correction, the original scalar scan and I/O size, writer A, Blake3 3.0.2
and ZstdSharp.Port 0.8.8. Validate each package graph and the 36-case
pilot first. These experimental pairs are separate from the reduced
release composition. Never add a consumer-visible pool or option.

- The control returns raw arrays immediately after use without clearing.
- Full requests clearing of the entire array on return to ArrayPool.
- Prefix clears through the furthest end of any buffer region offered
  to a read, recording the bound before issuing the read. Include the
  compaction case in the scanner, the old array on growth, the final
  one-byte probe and the piecewise long-record path. Reset the bound
  only when switching to a new array. A throwing or short stream can
  touch more than the count it reports.

Require matched ownership, once-only release, unchanged results, waits
for outstanding callbacks and reads, and no loss of exception or
cancellation. Inspect the returned content in separate fault controls.
Verify both normal and interrupted read paths with reusable arrays larger
than the immediate request. A negative control must detect a skipped wipe.
Clearing metadata, zeroing hashes or changing the reader lies outside
this experiment.

## Measurements and interpretation

Follow the [original protocol](CORE012-PAIR-PROTOCOL.md) for all statistics,
order, semantics and clocks. Use ten complete reversed three-arm blocks
per workload and TFM on Linux x64. Keep managed BLAKE3 fixed. Use empty
and 4 KiB memory inputs and the pre-read 64 MiB file for Scan, strict
Verify and integrity verification. Add the 64 MiB sequential FileStream
subclass for the latter. The concrete file takes the positional route.
Prepare manifests from the actual input before timing. Use the same
content for all arms, and measure completion through buffer release.
Keep process-wide CPU, wall, GC and memory separate from isolated counts.

The primary short-input question is the cost of returning the buffer in
integrity verification at 4 KiB. Protect every listed case. Reject any
coverage failure. Keep the current policy when any CPU or wall upper
bound exceeds 1.05, or confirmation is incomplete. Report the residual
in-process data lifetime and the distinction between requested clearing
and a guaranteed wipe. An experimental cost result cannot change a
security policy, define a confidentiality boundary or authorize a new API.
