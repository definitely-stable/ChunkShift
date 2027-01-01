# REPO-COMP-005 · A2.4d read pair

Refs #138, #144, #10. This short experiment addresses the
[hosted confirmation question](../../docs/research/results/REPO-COMP-138-DECISION-20261227-001.md#5-remaining-open-gates-before-production-default-promotion)
for the [original A2.4d](../../docs/research/results/REPO-COMP-001-A2-4D-EVIDENCE-20261227-001.md)
single-frame pair. Which random p95 latency and sequential throughput ratios
does `Z1-L3` achieve against `C0H` within each host, suite and holdout?
Does each restore verify the same logical data?

## Before capture

Use Git commit `73dae5419327e337089e3d747ecf3c2faa52cad5` (#626) including
its Core, Repository, central package pins, private lab and Python decoder.
The current P0 reader changed how it computes logical hashes. Linking current
Repository would change the control. Export only the necessary source into a
fresh temporary directory. Fail on any input or generated driver digest drift.
The driver selects two variants, records existing measurements after their timers,
retains both images temporarily and omits unrelated passes. Keep
`MeasureReadSampleAsync`, the quantile definitions, schedule, stage profiler,
corpus generator, writers and readers unchanged.

Use .NET 10 Release JIT with the current SDK 11 from `global.json`,
`Blake3` 3.1.0, `ZstdSharp.Port` 0.9.1, CPython 3.14 and stdlib
`compression.zstd`. Expose one processor to the worker. Use one worker process
per runner, default JIT settings, warm page cache. Record the runtime,
CPU, OS, SDK, backend, source revision, definition, UTC start, GitHub run
and attempt when applicable. Distinguish Linux x64 and Windows x64
(`sse42-x64`) from Linux ARM64 (`arm64-crc`). Require hardware CRC32C
for both readers including verification, across both suites. The historical
P0 writer uses portable CRC, the compressed writer uses hardware CRC.
This asymmetry limits interpretation of encode measurements.

## Workload

Run `blake3` then `sha256`. For each family scan all six original 4 MiB
versions with `fastcdc.gear.chunkshift.v1.64k`. Deduplicate versions 4–6 in
order excluding all keys from versions 1–3. Measure only those holdouts.

| Family in order | Chunks | Raw bytes | Published logical SHA-256 prefix | Raw groups in Z1-L3 |
| --- | ---: | ---: | --- | ---: |
| code-text | 156 | 12,582,912 | `8a24fbbfc7e3` | 0 |
| managed-binary | 177 | 12,582,912 | `6d3ae3ffb1d4` | 0 |
| game-asset-mixed | 71 | 6,892,642 | `3f8ca7f9e4e3` | 27 |
| incompressible-ctrl | 66 | 5,418,892 | `52f204670200` | 66 |

* Three builds each, `C0H` (P0 raw) then `Z1-L3` (CSCLAB03, one
  dictionary-free level-3 frame per chunk, cap 262,144 B). Match the
  historical **matrix** rule precisely. Store compressed iff the payload is
  strictly smaller (`MinSavingsBps = 0`). The separate 500 bps sweep and
  the production Fixed24 policy are outside this comparison.
* Per suite and holdout run one unscored full warmup (Z1-L3 first), then five
  measured blocks, C0H first on blocks 0, 2 and 4, Z1-L3 first on 1 and 3.
  Each observation verifies the image, reads 256 uncached single frames and
  restores all chunks sequentially with the original one-group cache.
  Draw ordinal `i` via little-endian first 32 bits of
  `SHA256(int32le(20261227) || int32le(i))` modulo chunk count.
* Keep the separate Z1-L3 stage profiler on code-text and managed-binary,
  one warmup plus three passes. Shares describe summed instrumented stages.
  Exclude calibration timings, machine-dependent local assemblies, other
  variants, guard sweeps and repack, which answer different questions.

## Acceptance and interpretation

Complete all 16 cells, 48 builds, 96 observations including warmups, and four
profiles within 120 seconds per trial including independent audit. Setup and
build are separate. A timeout or any missing input or failed check invalidates
the trial. Keep its failure record. Do not retry a failed observation or drop
outliers. A host must pass byte, schedule, logical identity, fallback,
geometry, CRC, sample order and metric reconciliation before interpretation.

* C# verifies each ChunkId and complete random and sequential output digests.
  Independently apply the historical `parse_cslab3` to all eight compressed
  images and the standalone P0 verifier to all eight controls. Reconcile
  ordered keys, lengths, logical bytes and seeded schedule from those images.
  Reject a mutated payload even after resealing the CSCLAB03 image. Python
  checks SHA-256 ChunkIds directly. For BLAKE3 it compares ordered keys,
  CRC32C and full logical SHA-256, leaving per-chunk hashing to the original
  .NET implementation. The full A2.4d audit expects 18 compressed images
  from nine variants. Leave that gate intact and use its parser here.
* Per block retain nearest-rank p50, p95 and p99 (ranks 128, 244, 254 of
  256), plus the existing verification, amplification, CPU, allocation and
  peak working set metrics. Use **ratios of five-block medians** for p95 and
  sequential MiB/s and show dispersion. Report each suite, family and host
  separately. Random timing includes verified reads, with aggregate SHA-256
  outside the timer. Sequential throughput includes aggregate SHA-256.
  The original peak is process cumulative. Encoder allocation is the last
  build. The original `packv1_equiv` column models P0 metadata and cannot
  describe Fixed24 storage.
* Compare deterministic geometry and compressed image digests across hosts.
  P0 PackIds are random. Record each digest individually. Preserve ratios
  even when direction differs from the original Windows result. This screen
  sets no speed threshold. Its scope excludes release qualification, wire
  freeze, production defaults, independent timing replications and cold disks.
  Keep a separate RunId per host and retain only compact diagnostics.

See [reproduction](README.md) for staging, capture and replay.
