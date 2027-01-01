# CORE011-CSM-004 — matched ready records and full Create

> Historical record from [the archived research tree](https://github.com/definitely-stable/ChunkShift/blob/d48b7cf7b74ad2933e8d1606b836bc0fb6ed5829/docs/benchmarks/CORE012-WRITER-OUTPUT.md).
> Original Markdown SHA-256 `e9aa514daae8c2c9033259f58b054a67fa339e0832bf98e91b992f07cef98185`.
> The original package versions, workloads and decisions apply only to that series.

Additional diagnostic for #154, recorded 2026-12-30 before collecting
this series. Keep the [full Create](https://github.com/definitely-stable/ChunkShift/blob/d48b7cf7b74ad2933e8d1606b836bc0fb6ed5829/docs/benchmarks/CORE012-PAIR-PROTOCOL.md) and
[synthetic ready-record](https://github.com/definitely-stable/ChunkShift/blob/d48b7cf7b74ad2933e8d1606b836bc0fb6ed5829/docs/benchmarks/CORE012-SECONDARY-PROTOCOL.md) runs intact.
This series answers a narrower question. Does the cost of the same
encoder change when chunk discovery and hashing are part of the call?
The first two series use different input sets, output sinks and GC
preparation, so subtracting their times would give a misleading answer.

## Shared work

Use the three reviewed encoder sources from the original A/B/C package
experiment, before introducing the other release changes. Build the
separate writer harness with those sources for both TFMs. Run a functional
pilot on all arms before any timings. Read the immutable
[1 MiB and 384 MiB inputs](https://github.com/definitely-stable/ChunkShift/blob/d48b7cf7b74ad2933e8d1606b836bc0fb6ed5829/benchmarks/core012/inputs.json) outside
the timed interval, using one byte array per process. Use a read-only
memory stream. The short input must have between one and 64 records, and
the large one more than 4,096. Record the observed counts per suite.

Use the production scan to obtain ordered IDs and lengths. Compare an
encoder session over those records against public Create on the same
bytes. Check complete output bytes, write counts, result lengths,
ManifestId, FileDigest, record count and block count before timing.
Repeat the witness checks on every arm. Use the same bounded copying
stream for all timed outputs. Reset it each time. Do not retain all
manifests. Preloaded content and pairs remain live on both paths.

## Sampling and interpretation

Linux x64, four logical processors, SDK 10.0.405, .NET 8.0.34 and
10.0.16. Use managed Blake3 3.1.0, ZstdSharp.Port 0.8.8, the larger
scanner read and automatic dispatch, as in the original writer controls.
Test both hash suites, BIDX off and on. Use these session counts per
isolated process after warm-up.

| Input | Ready records | Public Create |
| --- | ---: | ---: |
| 1 MiB | 8,192 | 512 |
| 384 MiB | 512 | 2 |

Use ten complete blocks per input, suite, index setting and runtime.
Run A, B and C for ready records followed by A, B and C for Create
on even blocks. Reverse the entire order on odd blocks. No concurrent
builds, profiling or measurements on this machine. Match explicit
pre-window GC, process counters and the 1 s idle observation on the two
paths. Do not compare this idle observation to the natural-idle budget.

Use the primary protocol's interval algorithm on matched per-session
values. Report B/A and C/B separately within each path. Within each
variant, also report ready time divided by total Create time per session.
Use corresponding CPU costs and allocation differences. These are ratios
of two separately observed costs. They do not decompose the wall clock
of one call. Exclude no completed blocks. Reject a series with witness
differences, incomplete coverage or a changed binary. Use a fresh RunId
for a replacement series. This supplemental experiment does not authorize
an encoder change, override a protected workload or reopen reader work.
