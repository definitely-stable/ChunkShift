# CORE-VERIFY-004 — cancellation, faults and buffer ownership

| Field | Value |
| --- | --- |
| EvidenceId | `CORE-VERIFY-004/EVIDENCE-20261230-501` |
| Status | EVIDENCE_READY |
| Issues | #186 and #152 |
| Implementation | Isolated changes to the existing engineering verifier |
| Date | 2026-12-30 |

## Hypothesis and frozen decision rule

Can the public integrity verifier give a result after skipping work, strand a
producer or return a buffer before its last read? Every issued array must
be returned exactly once. Every verified range must be accounted for. A
failure must be observable, even if it races cancellation. Violating any
invariant blocks that implementation. A valid integrity result alone
cannot attest to the content boundaries or the origin of the manifest.
The [package protocol](../../benchmarks/CORE012-PAIR-PROTOCOL.md)
addresses throughput separately.

## Compared lanes and included runs

The [run ledger](core012/verify-runs.csv) gives full RunIds, source SHAs,
test overlays, commands, results and artifact SHA-256 values. TRX provides
the test times. For diagnostic programs the timestamps bound the output
capture (creation and last write of the original tee file). Each group
of public probes shares one capture across both TFMs. These timestamps
are for provenance only. Linux x64
on AMD EPYC 9V74, SDK 10.0.204, four logical processors, .NET 8.0.34 and
10.0.8 JIT. Each test group produced a separate result per TFM.

| Run numbers | Lane | Observation |
| --- | --- | --- |
| 501–504 | 4a7ffea public API and tracking pool seam | First read, growth and long-record faults |
| 505–510 | 4dc794a, then 92e0497 | Sequential ownership and explicit cancellation |
| 511–514 | 92e0497, then 4800348 | Worker startup, producer interruption, completion and failures |
| 515–520 | 07476a2, then 2ab337f | Range count, public retest, Manifest tests |
| 521–543 | 7bdf97a | Ordinary diagnostic scheduling |
| 544–549 | f24161b | Deliberate overlap barrier |

These are the original worktree revisions. The integrated verifier at
`ba76cf4` has the same source SHA-256 as 07476a2,
`57f33faae13e8f4112358aa95a53ed059e52a55098ab9333d42ee6af48dac190`.
The corresponding tests and diagnostic harness are included at `41f1d26`.

## Reproduction

Use a fresh checkout for each overlay. On the fixed source, run

```bash
export DOTNET_PROCESSOR_COUNT=4
dotnet restore ChunkShift.slnx -m:1
dotnet build ChunkShift.slnx -c Release --no-restore -m:1
dotnet test tests/ChunkShift.Tests -c Release --no-build --no-restore \
  --filter 'FullyQualifiedName~ChunkShift.Tests.Manifest'
```

Replay the counter rows from the [harness instructions](../../../benchmarks/experiments/core012-verify/README.md)
at `41f1d26`. Use the type, K, W and barrier flag for each row in the
[raw counters](core012/verify-counters.csv) and a new process per row.
SHA-256 of the deterministic 64 MiB input is
`e6a62684494548c637c0f7ba214b36452dee146c87f9c079291fe2d8a097f942`.
The CDC and dense manifests have hashes
`73ae9c9b6a411be8611ba554c6c4dbe40e7c392300d8e6a49694c329a258b78d`
and `6192360d65a2c938f7bcb5fad12688ca2d9f24d06e2c89ad5e0dd83d7f829992`.
The separate replay archive with negative overlays, public probes, original
data, TRX files and validators is
`CORE-VERIFY-004-EVIDENCE-20261230-501.zip` (SHA-256
`c31f204c52c146487895caff02f8f6bd517d8161dfde1c392e41bba3c84434b8`).

## Semantic checks and results

The [original public probes](core012/base-probe.jsonl) show an unmatched
rent after a failed first read. After growth, the 64 KiB array was returned
twice and the 4 MiB replacement was never returned. These events establish
a breach of ownership. They do not measure permanently lost memory.
Assigning the current owner before awaiting the read also protects the
failed replacement-rent path.

A stream ignoring its token returned success after 65 short reads. With
positional reads a different file was accepted after caller cancellation
between producer EOF and worker completion. The same changed bytes without
cancellation failed with Content. Worker startup and blocked-manifest fault
controls hit the 30 s guard on each TFM. The [fixed probes](core012/fixed-probe.jsonl)
had nine expected outcomes on each runtime. The Manifest group passed
342 tests per TFM, including strict versus integrity-only behavior,
forward-only fallback, nonzero offsets, checked totals, 256/4096 records
and 4/8/12/16 MiB ± 1. The arithmetic test exercises signed-long limits
without allocating a giant file.

The 29 diagnostic processes reported 2,085 matched rents with zero
outstanding. In one ordinary .NET 10 K=64 W=4 launch, 43 calls overlapped,
with 166 active arrays (664 MiB). Only six calls overlapped in the
corresponding .NET 8 launch. The following observations deliberately
synchronize all 64 calls. Each cell represents one run.

| Runtime | Worker cap | Peak leases | Actual content storage | Max sampled queue | RSS after 1 s | Gen2 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 10 | 1 | 64 | 256 MiB | 2/2 | 304.6 MiB | 2 |
| 10 | 2 | 128 | 512 MiB | 4/4 | 560.3 MiB | 3 |
| 10 | 4 | 256 | 1,024 MiB | 8/8 | 1,074.2 MiB | 3 |
| 8 | 4 | 256 | 1,024 MiB | 8/8 | 1,070.4 MiB | 4 |

The independent sequential path used 256 MiB plus small EOF probes. With
W=4, 584 and 596 MiB of arrays respectively remained reachable after
forced collections. Several roots can keep those arrays alive. For the
705-record manifest the final list slots cost 57,568 bytes over 17 ranges
per call. For 65,536 records the slots alone took 3.5 MiB over 16 ranges.

## Exclusions and limitations

No completed rows were dropped. Early restore and VSTest IPC failures
preceded execution. Dense input stopped at K=16. Counts include probe
overhead. A barrier demonstrates reachability of a bound. Ordinary
scheduling, other applications, other platforms and sustained service
loads can yield different retention. This record supplies no NativeAOT,
Windows, ARM64 or package qualification. A stream that ignores cancellation
and never completes a read may still prevent completion.

## Decision and consequences

Keep the independent ownership, cancellation, lifecycle and overflow
fixes under review. Retain the current worker policy for the engineering
experiments. Neither a global cache nor an additional public control
follows from these counts. Recheck exception priority for any additional
cancellation callbacks. The decision to expose this API in another package
requires separate evidence from uninstrumented builds.

## References

[Verifier](../../../src/ChunkShift/Manifest/CsmIntegrityVerifier.cs),
[previous experiment](CORE-VERIFY-003-EVIDENCE-20261227-002.md) and
[package comparison protocol](../../benchmarks/CORE012-PAIR-PROTOCOL.md).
