# CORE011-CSM-004 — writer controls in the reduced packages

> Historical record from [the archived research tree](https://github.com/definitely-stable/ChunkShift/blob/d48b7cf7b74ad2933e8d1606b836bc0fb6ed5829/docs/benchmarks/CORE012-WRITER-PACKAGES.md).
> Original Markdown SHA-256 `5247c2a6f89c674197a9bb15986009ba6d1a0519bd760a09549ae261b52f89a4`.
> The original package versions, workloads and decisions apply only to that series.

Registered 2026-12-30 before collecting this series. Refs #154 and #152.
The first local A/B tree screen saved more than 128 KiB per session on
both runtimes. Its large-file cost intervals missed the limits. That
screen used managed 3.1.0, automatic dispatch and larger scanner reads.
None of those changes has qualified for transfer. Retain the original
results and their decision. This question concerns the actual combination
of dependencies and scanner intended for transfer.

## What stays fixed

Use the cleanup-only package reduction with Blake3 3.0.2, ZstdSharp.Port
0.8.8, original scalar scanner and I/O, original pool policy, original
verification surface and identical Patching sources. Compare A, the
unmodified encoder, with the reviewed B and C patches from the
[writer experiment](../../benchmarks/experiments/core012-writer/README.md).
Require the recorded encoder digests and no other source changes between
arms. Use a unique local version and an isolated restore per package pair.
Do not install an experimental writer in the working source tree.

Check all arms on both frameworks against the same 36 pilot outputs from
the published control before sampling. The full writer correctness
checks and growth trigger are recorded in
[the writer evidence](../research/results/CORE011-CSM-004-EVIDENCE-20261230-550.md).
Use the same 2,048 real files, 256 MiB and 384 MiB generated files, two
hash suites, BIDX settings and repetitions as the full Create A/B screen.
Keep the empty case. Compare A to B, B to C and A to C directly on
matched blocks. Run ABC on even blocks and CBA on odd blocks, ten
complete blocks per case on each hosted Linux x64, Linux ARM64 and
Windows x64 runner for net10.0 and net8.0. Every cell starts a fresh
consumer process. Do not mix hosts, runtimes or runs.

## How to decide

Use the [original intervals, counters and budgets](https://github.com/definitely-stable/ChunkShift/blob/d48b7cf7b74ad2933e8d1606b836bc0fb6ed5829/docs/benchmarks/CORE012-PAIR-PROTOCOL.md)
without changing the thresholds. For both tree suites require a lower
bound of at least 131,072 B/op saved. Protect all rows on every host and
framework with upper bounds of 1.05 on wall and CPU costs and 8 MiB
on the change in RSS after one second of natural idle. A missing,
unverified or inconclusive result defers the corresponding option.
Require byte-identical CSM and matching witnesses throughout. A contract
failure rules out that variant regardless of speed.

For B require B versus A. For C require C versus B and C versus A.
Prefer B if C lacks an independent incremental benefit within budget.
Keep A if neither qualifies. Passing this comparison would still require
a separate production change, protected full-pair confirmation and the
complete set of contract checks on that composition. This comparison
does not reopen the reader decision or qualify any other scanner.
