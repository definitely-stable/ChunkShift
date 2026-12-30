# REPO-PACK-001 · Fixed24 and Repository Pack v1

| Field | Record |
|---|---|
| EvidenceId | `REPO-PACK-001/EVIDENCE-20261230-001` |
| Status | EVIDENCE_READY |
| Decision | DEFER architectural freeze and production defaults |
| Owning issues | #144 and #145, with compression input for #138 |
| Implementation | Local branch `feat/144-pack-v1-fixed24`, Refs #144. No PR or remote action |
| Date | 2026-12-30 |

> **BLOCKED for revision 7c64e7d.** Final review after this run found
> acceptance of invalid single-symbol FSE probability tables in frames
> whose content fits in the window. Both readers also needed stricter
> checks on the FSE alphabet for Huffman weights. The original measurements
> and verdicts below describe that revision only. They do not qualify a
> corrected reader. See `cae77bf` for the new regression cases and fix.
> Repeat the unchanged protocol on a clean revision, with separate run
> identifiers, before evaluating the candidate again. The
> [follow-up record](REPO-PACK-001-EVIDENCE-20261230-002.md)
> covers the corrected readers and separate runs 005–007.

## Hypothesis and frozen decision rule

Can the reader use a 24-byte directory entry and a 36-byte full-key
lookup entry, bound all working buffers, isolate a frame and recover the
complete physical map, with a choice of Raw or independent zstd per frame?
What does this cost relative to the old raw pack and lab-only layouts?

The [preregistered protocol](../REPO-PACK-001-FIXED24-PROTOCOL.md)
at `32cff4d` precedes both retained runs. A wrong logical identity, false
acceptance, unaccounted byte, mismatched map or codec call in the transfer
step fails the corresponding gate. The R0 64-byte primary-index investigation
target excludes auxiliary structures. It is not a resident-memory or
global-index SLO. No universal throughput, latency, allocation or RSS
threshold was inferred. The owner selected the width independently of
any speed claim.

**Arithmetic.** For equal N and stored bytes the directory shrinks from
32N to 24N (25%) and both tables together from 68N to 60N (11.7647%).
At N = 65,536 that is 4,456,448 → 3,932,160 bytes. For the same raw input
the total difference is `8N + 168(P0 pack count − v1 pack count)`. At
2,409 frames the equal-count saving is 19,272 bytes. For mixed packs add
the measured difference in stored payload and use the actual pack counts.

## Compared lanes

* **Width control.** The same checked widened records, offsets, keys and
  probes with Fixed32 or Fixed24. Wide controls exercise both lengths
  beyond UInt32. Direct hash-sorted records, split keys and metadata (SoA)
  and materialized frames are lab-only alternatives. The reverse map is
  charged wherever required for equivalent physical traversal.
* **File paths.** `p0` is the historical private raw implementation,
  `raw` the candidate with compression off, `z3` opt-in per-chunk L3 with
  a 500 bps cutoff. All three use portable CRC32C. The suffix `h` requests
  acceleration. `z1h` is the L1 counterpart. P0 verification also opens the
  index. Its first open performs a whole-pack check. Candidate structural
  open reads only metadata. Direct ingest also differs in guarantees.
  Candidate installation includes flush, a second verification and
  no-replace promotion. Isolate width effects in the controls.
* **Fixed-boundary replay.** Reuse the earlier CSCLAB03 writer, the A2.4d
  generator and calibration/holdout split. Measure the matching one-pack
  P0 and candidate file sizes at a 64 MiB target. Use strictly-smaller
  L1 and L3 for these size comparisons. The historical Windows raw JSON
  is absent from the source snapshot. This replay never infers bytes
  from rounded percentages.
* **Inputs.** The 256 MiB mixed stream, synthetic low entropy and
  incompressible data, one-byte final CDC chunk and 65,537 declared
  unique eight-byte objects are distinct workloads. A2.4d includes a
  synthetic managed-binary holdout. The separate real input uses five
  freshly built Release assemblies. See
  [source locks](../../../tools/repository-pack-v1-bench/corpus-lock.json)
  and each manifest's binary digests. Measurements use Blake3 3.1.0 and
  ZstdSharp.Port 0.9.1 without backend changes.

## Included runs and reproduction

Both runs use clean `7c64e7d5f8739e2016e8f384f61037676e8a81d2`.
See [exact commands](data/REPO-PACK-001-20261230-001/README.md),
[lab definitions](../../../tools/repository-pack-v1-bench/README.md)
and [verification data](data/REPO-PACK-001-20261230-001/verification.json).
The raw JSONL archives retain individual timings, per-process workload and
result digests, calibration, order, cache and byte counters. Each manifest
binds its archive by SHA-256. Run the independent Python auditor on each
directory to reconstruct all medians, ranges and paired ratios.

Both runs used Debian 13 on the same Linux x64 cloud computer, AMD EPYC
9V74, five CPUs in the effective cpuset, a four-CPU cgroup quota and 32 GiB.
Storage was overlayfs. The .NET 10.0.16 worker reported four logical CPUs,
SDK 10.0.405 and Python 3.14.10 supplied the toolchain. Tiered compilation
was disabled. One worker ran at a time. The experiment-definition SHA-256
was `695a735769c1a46f0bad9889c552c205e352f57cfb0d055ca26932ceaaa5b53d`.

| Engine | RunId after `REPO-PACK-001/` | UTC on 2026-12-30 | min | Data |
|---|---|---|---:|---|
| JIT | `RUN-20261230-001-7c64e7d-linux-x64` | 06:29:52–07:56:57 | 87.1 | [manifest](data/REPO-PACK-001-20261230-001/jit/manifest.json) · [raw](data/REPO-PACK-001-20261230-001/jit/raw.jsonl.gz) |
| AOT | `RUN-20261230-003-7c64e7d-linux-x64` | 08:48:43–10:08:52 | 80.2 | [manifest](data/REPO-PACK-001-20261230-001/aot/manifest.json) · [raw](data/REPO-PACK-001-20261230-001/aot/raw.jsonl.gz) |

Both runs used all sections. Seeds were 144024 (controls), 144001
(mixed), 991144 (queries) and 20261227 (replay queries). Each run
comprised one preparation, 72 single-file size checks, 6 micro workers
and 384 path workers. Timings of size checks are excluded by design.
Each audit regenerated its original summary byte for byte. The
[paired check](data/REPO-PACK-001-20261230-001/compare.py) also compared
the workloads and key maps, replay images, per-call control digests,
pack geometry, byte counts, codec calls, query schedules and restore
digests across runtimes. Pack IDs and full physical digests are intentionally
fresh in each worker.

| Diagnostic | JIT | NativeAOT |
|---|---:|---:|
| Seconds of cgroup throttling across the run | 9.36 | 2.65 |
| Throttled scheduling periods, % | 0.32 | 0.14 |
| Micro cells with a minimum below the 40 ms calibration target, of 232 | 74 | 84 |
| Micro cells with a median below target | 1 | 0 |
| Shortest measured micro batch, ms | 12.83 | 9.39 |
| Warm open/tail cells hitting the prespecified cap at least once, of 136 | 27 | 29 |

All 1,392 measured micro batches per engine were retained. Of those,
95 JIT and 98 NativeAOT batches were shorter than 40 ms. Of the 408
timed candidate batches per engine for each warm I/O operation, 48
and 55 suffix batches and 67 and 67 open batches ran below 20 ms.
The cap was reached in 29 and 35 suffix batches and 59 and 69 open
batches. Only 12 JIT and 23 NativeAOT opens and no suffix batches
were both capped and short. This breakdown excludes size-only runs. Short batches and outliers remain in the data. Use the
raw samples to inspect variability before drawing conclusions about small
differences. The host can still have short-lived contention.

## Semantic and compatibility checks

The comparison base was a clean `origin/main` at
`4a7ffea36137d0c04a7ebb6372f7ecfded7e7b8c` after #626–#628.
Its Release restore, build, 4,093 solution test executions (486 Repository),
repeat Repository run, pack and crash labs, P0 oracle, BLAKE3 self-test
and research registry passed locally. No existing solution failure was
waived. The internal Repository assembly is non-packable. It now references
the version of ZstdSharp.Port already pinned centrally, independent of
Patching. Core still depends only on Blake3 at runtime.

| Gate | Result on the implementation revision |
|---|---|
| SDK 10.0.204, Release solution | PASS. Restore and build, zero warnings. 4,165 executions across Core net8.0 and net10.0 (877 each), Patching (1,659), CLI (194) and Repository (558). A repeat of the 558 and both standalone lab builds passed |
| Independent fixtures | PASS. FastCDC reference and 48 preset digests, BLAKE3 37, CSM 62, CSP 125 including forward-only apply, 10 differential-evidence tests |
| Additional compatibility | PASS. 14,715 CSM cases, 8,440 CSP cases including forward-only apply and 50,000 zstd frame comparisons. Zero disagreements |
| Local package and consumer checks | PASS. Both dependency contracts intact. Patching evidence identical over the fresh Core package and Core 0.1.0 |
| Pack lab | PASS. 28 Python tests including existing P0, 44 reproducible images (11 valid) and 21 external examples (7 valid). All given full-verification verdicts matched |
| Independent interoperability | PASS. Exact writer matches for 10 + 6 supplied-payload images. Each set has one accepted, reader-only optional-hint case. Independent export of six C# images recovered 136,196 bytes each, with all 30 locations for 10 suite-qualified keys rebuilt from the files alone |
| zstd | PASS. 232 generated images (227 exact writer matches and 5 reader-only hints), 315 multiblock profiles, four distance cases and four nonzero reserved-mode cases. Same identity and extent checks in both directions |
| Seed 144 | PASS. 10,000 wide-integer geometry and rotation cases. Short campaign 6,123 total including 500 generated, prefixes and trailers (115 accept, 6,008 reject). Separate long campaign 65,536 generated plus 44 fixtures (11,331 accept, 54,249 reject). No C#/Python mismatch |
| NativeAOT Linux x64 | PASS. Serviced SDK 10.0.405, .NET 10.0.16, GCC 14.2.0 and PowerShell 7.6.1. Trimmed self-contained executable ran with dynamic code off. Both engines matched 12 exact cases, eight existing and four mixed, with six rejection checks in each new lane |
| CPU fallback | PASS. Portable and SSE4.2 paths agreed. With hardware intrinsics disabled, 72 Pack tests passed and the JIT probe reported portable CRC even on opt-in lanes with byte-identical normalized results |
| Process loss | PASS locally. 24/24 cases at 12 distinct cuts. Independent reopened contents, absence before installation, complete image afterwards, retry and collision behavior checked |
| Research and workflow wiring | PASS locally. Eight benchmark audit tests, registry check, actionlint 1.7.12 on all four changed workflows and whitespace checks |
| Hosted CI, Heavy Validation, CodeQL, hosted ABI matrix | NOT RUN. No remote changes or dispatch. Retain the serialized Windows test steps. The probe workflow targets Windows x64, Linux x64 and Linux ARM64. The separate manual campaign runs six real OS/engine lanes |
| Dedicated NVMe, other storage and power-loss tests | NOT RUN. No extrapolation from overlayfs or SIGKILL to device durability. No backend ACK |

The campaigns overlap. Their fingerprints differ. Do not add the
counts as if all images were unique. The supplied-image digest identifies
test input even for deliberate damage. Both readers validate structure,
CRCs, the exact zstd boundary and logical keys before full acceptance.
Resealed mutations include wrong logical hashes with valid outer CRCs.
The Python implementation uses independent serialization, pure Python
BLAKE3 and libzstd via `compression.zstd`. Its default aggregate decoded
limit is 512 MiB versus 1 GiB per pack in the internal .NET profile. Verdict
agreement applies inside the common configured limits.

### Corrections made during validation

* The old end-of-payload formula on the one-frame Raw `abc` example
  yields 59 instead of 67. Deduplication now uses the verified directory
  start, or the written end of the active file. `PackRangeTests` checks
  the actual seekable-stream request for the final three bytes at
  4 GiB + 64, in addition to the arithmetic-only cases.
* The compressor can need more destination space than the stored result.
  A 19-byte fit could incorrectly fail when the destination also had a
  19-byte cap. A separate bounded candidate workspace fixes this without
  charging scratch to the physical pack. Sealing now requires successful
  close and reconciliation. Import checks decoded work before decoding.
  A stale structural index cannot authorize a fresh physical verification.
* Two decoders agreeing on output alone did not establish the window
  invariant. A match at distance 1,025 inside a 1,024-byte window could
  succeed. A bounded metadata check now verifies explicit distances when
  content exceeds the window. Payload decoding remains with the codec.
  The boundary follows the [Zstandard clarification](https://github.com/facebook/zstd/commit/2758952e767889fe04600b7e9a3daf157f41cf7a)
  allowing exact equality. Distances 1,024 and 1,152 at their respective
  limits pass. Each next value fails. Both installed codecs already
  rejected the four nonzero mode-bit cases. The candidate explicitly
  requires both reserved bits clear for every nonempty sequence section.
* Linux x64 NativeAOT restore under SDK 10.0.204 failed package audit
  (NU1903 on the bundled ILCompiler versions). The serviced SDK is allowed
  by the existing `latestFeature` policy. Warnings as errors, trimming and
  AOT checks stay enabled. No provider, package baseline or public API
  change was used to bypass a gate.

## Acceptance audit for #144

These references use [candidate sections](../../architecture/PACK-V1-CANDIDATE.md) and line numbers at `7c64e7d` in the
[implementation](../../../src/ChunkShift.Repository/Packs/) and
[test](../../../tests/ChunkShift.Repository.Tests/Packs/) roots, omitting
`.cs`. The first column follows the issue's checklist in order.
[Verification data](data/REPO-PACK-001-20261230-001/verification.json)
includes exact corpus fingerprints and the process-case ledger.
PASS means the stated scope on this Linux x64 host.

| #144 | Implementation | Test | Evidence | Status |
|---|---|---|---|---|
| 1. Independent PackId and PackDigest | §1, [PackWire 10](../../../src/ChunkShift.Repository/Packs/PackWire.cs#L10), [PackVerification 33](../../../src/ChunkShift.Repository/Packs/PackVerification.cs#L33) | [PackVectorTests 91](../../../tests/ChunkShift.Repository.Tests/Packs/PackVectorTests.cs#L91), [PackRecoveryTests 13](../../../tests/ChunkShift.Repository.Tests/Packs/PackRecoveryTests.cs#L13) | All trusted descriptor fields and live source checked, new digest after copy | PASS |
| 2. One suite | §§1–2, [PackIngest 111](../../../src/ChunkShift.Repository/Packs/PackIngest.cs#L111), [PackReader 173](../../../src/ChunkShift.Repository/Packs/PackReader.cs#L173) | [PackIngestTests 58](../../../tests/ChunkShift.Repository.Tests/Packs/PackIngestTests.cs#L58), [132](../../../tests/ChunkShift.Repository.Tests/Packs/PackIngestTests.cs#L132) | Suite rotation, two namespaces, real CDC and duplicate handling | PASS |
| 3. Versioned format | §2, [PackWire 10–63](../../../src/ChunkShift.Repository/Packs/PackWire.cs#L10-L63), [PackReader 94](../../../src/ChunkShift.Repository/Packs/PackReader.cs#L94) | [PackVectorTests 13](../../../tests/ChunkShift.Repository.Tests/Packs/PackVectorTests.cs#L13), [68](../../../tests/ChunkShift.Repository.Tests/Packs/PackVectorTests.cs#L68) | 44 vectors, external examples, feature and P0 rejection checks | PASS |
| 4. Bounded suffix | §4, [PackReader 68](../../../src/ChunkShift.Repository/Packs/PackReader.cs#L68), [94](../../../src/ChunkShift.Repository/Packs/PackReader.cs#L94) | [PackRangeTests 10](../../../tests/ChunkShift.Repository.Tests/Packs/PackRangeTests.cs#L10), [40](../../../tests/ChunkShift.Repository.Tests/Packs/PackRangeTests.cs#L40), [152](../../../tests/ChunkShift.Repository.Tests/Packs/PackRangeTests.cs#L152) | One 104-byte interval, independent of short reads. No payload at open | PASS |
| 5. Independent frames | §3, [PackDecoder 45](../../../src/ChunkShift.Repository/Packs/PackDecoder.cs#L45), [ZstdWindowGuard 38](../../../src/ChunkShift.Repository/Packs/ZstdWindowGuard.cs#L38) | [PackCodecTests 49](../../../tests/ChunkShift.Repository.Tests/Packs/PackCodecTests.cs#L49), [79](../../../tests/ChunkShift.Repository.Tests/Packs/PackCodecTests.cs#L79), [146–208](../../../tests/ChunkShift.Repository.Tests/Packs/PackCodecTests.cs#L146-L208), Python oracle tests | 232 codec images, window and sequence boundaries, 315 long profiles, dictionary refusal | PASS |
| 6. Independent orderings | §2.2, [PackWriter 176](../../../src/ChunkShift.Repository/Packs/PackWriter.cs#L176), [PackIndex 33](../../../src/ChunkShift.Repository/Packs/PackIndex.cs#L33), [95](../../../src/ChunkShift.Repository/Packs/PackIndex.cs#L95), [112](../../../src/ChunkShift.Repository/Packs/PackIndex.cs#L112) | [PackRawTests 61](../../../tests/ChunkShift.Repository.Tests/Packs/PackRawTests.cs#L61), [PackVectorTests 13](../../../tests/ChunkShift.Repository.Tests/Packs/PackVectorTests.cs#L13) | Full maps including ordinals and permutations, sparse read beyond 4 GiB | PASS |
| 7. Physical checksum | §2.3, [PackIndex 163](../../../src/ChunkShift.Repository/Packs/PackIndex.cs#L163), shared CRC32C | [PackVectorTests 13](../../../tests/ChunkShift.Repository.Tests/Packs/PackVectorTests.cs#L13), probe, micro | Exact byte equivalence and portable/SSE4.2 timings. Keep CRC32C over every stored frame | PASS here, ARM64 NOT RUN |
| 8. Rebuild | §4, [PackRebuilder 30](../../../src/ChunkShift.Repository/Packs/PackRebuilder.cs#L30) | [PackIngestTests 14](../../../tests/ChunkShift.Repository.Tests/Packs/PackIngestTests.cs#L14), [PackRecoveryTests 92](../../../tests/ChunkShift.Repository.Tests/Packs/PackRecoveryTests.cs#L92), [166](../../../tests/ChunkShift.Repository.Tests/Packs/PackRecoveryTests.cs#L166) | Deleted derived indexes, permutations, orphans, alternatives, repeated ID refusal and independent map of 30 locations | PASS |
| 9. Malformed input and limits | §§3–4, [PackLayout 131](../../../src/ChunkShift.Repository/Packs/PackLayout.cs#L131), [PackReader 94](../../../src/ChunkShift.Repository/Packs/PackReader.cs#L94), [PackIndex 33](../../../src/ChunkShift.Repository/Packs/PackIndex.cs#L33) | [PackLayoutTests 13–73](../../../tests/ChunkShift.Repository.Tests/Packs/PackLayoutTests.cs#L13-L73), [PackRangeTests 40–167](../../../tests/ChunkShift.Repository.Tests/Packs/PackRangeTests.cs#L40-L167), v1_differential.py | Wide-integer and sparse checks, all cuts, resealed mutations, exact verdicts and maps | PASS on recorded campaigns |
| 10. Bounded writer | §§5, 7.1, [PackWriter 100](../../../src/ChunkShift.Repository/Packs/PackWriter.cs#L100), [176](../../../src/ChunkShift.Repository/Packs/PackWriter.cs#L176), [PackIngest 111](../../../src/ChunkShift.Repository/Packs/PackIngest.cs#L111), [173](../../../src/ChunkShift.Repository/Packs/PackIngest.cs#L173) | [PackBudgetTests 11–160](../../../tests/ChunkShift.Repository.Tests/Packs/PackBudgetTests.cs#L11-L160), [PackCodecTests 125](../../../tests/ChunkShift.Repository.Tests/Packs/PackCodecTests.cs#L125) | Exact admission, rollback and dense rotation at 65,537. See resource measurements | PASS |
| 11. Physical target matrix | §5, [PackLayout 138](../../../src/ChunkShift.Repository/Packs/PackLayout.cs#L138) | matrix, stress, replay | 16/32/64/128 MiB, P0 and both candidate policies. No target on wire | PASS here, further hosts NOT RUN |
| 12. Encoded transfer | §7, [PackVerification 33](../../../src/ChunkShift.Repository/Packs/PackVerification.cs#L33), [60](../../../src/ChunkShift.Repository/Packs/PackVerification.cs#L60), [69](../../../src/ChunkShift.Repository/Packs/PackVerification.cs#L69) | [PackRecoveryTests 13](../../../tests/ChunkShift.Repository.Tests/Packs/PackRecoveryTests.cs#L13), [70](../../../tests/ChunkShift.Repository.Tests/Packs/PackRecoveryTests.cs#L70), [92](../../../tests/ChunkShift.Repository.Tests/Packs/PackRecoveryTests.cs#L92), probe | Exact stored bytes, no transfer codec calls. Separate source and destination checks | PASS |
| 13. Local installation | §§5, 7, [PackFile 58](../../../src/ChunkShift.Repository/Packs/PackFile.cs#L58), [106](../../../src/ChunkShift.Repository/Packs/PackFile.cs#L106) | [PackInstallTests 16–156](../../../tests/ChunkShift.Repository.Tests/Packs/PackInstallTests.cs#L16-L156), v1_process.py | 12 faults and 12 real terminations. Only a complete file visible after promotion | PASS on this filesystem |
| 14. Stable logical identity | §1, [PackIngest 66](../../../src/ChunkShift.Repository/Packs/PackIngest.cs#L66), [PackDecoder 15](../../../src/ChunkShift.Repository/Packs/PackDecoder.cs#L15) | solution, independent CSM/CSP, consumers | No Core, Patching, public API, profile or golden-vector changes. Ordered identities checked per suite | PASS |

P0 already exercised independent physical IDs, raw streaming, full verification
and raw rebuild. The new tests cover candidate-only bytes, mixed payloads,
structural and single-frame reads, separate decoded-work limits, exact
copy-through and cross-language agreement. They retain the old P0 gates.
Local installation treats only explicitly selected paths as rebuild inputs.
A physical multiset cannot recover lost occurrence order or establish which
objects the catalog authorizes.

## Results

These are separate Linux x64 measurements. Tables report medians across six
processes per configuration. An interval is the observed minimum and maximum
of the **paired per-round ratios**, numerator first. A time ratio below
one favors the numerator. Do not divide displayed medians to reconstruct a
paired result. For independent continuous pairs the two-sided interval for
the population median has 96.875% coverage. Shared-host noise, serial
dependence and many comparisons limit that interpretation here. Treat these
as descriptive ranges. There are no discarded observations.

### Width without codec or file I/O

The two absolute columns are nanoseconds to decode one record into
the same widened output. Each batch measures a mean per operation, with an
empty-dispatch correction. Ratios compare Fixed24 to Fixed32 for each
operation. Scanning here consumes metadata. The separate `scan-keys`
control consumes the complete key as well. The last row is a stress ceiling.

| Mode | N | 32, ns | 24, ns | Decode 24/32 | Scan 24/32 | Ordinal 24/32 | Lookup 24/32 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| JIT | 20 | 13.51 | 13.40 | 0.93 [0.09–2.08] | 0.90 [0.22–1.40] | 0.96 [0.73–1.10] | 1.07 [0.42–1.53] |
| JIT | 177 | 15.11 | 14.94 | 0.80 [0.54–1.78] | 1.02 [0.80–1.38] | 0.99 [0.55–1.11] | 0.96 [0.74–1.19] |
| JIT | 256 | 13.62 | 12.04 | 0.91 [0.58–1.36] | 0.96 [0.68–1.53] | 0.95 [0.81–1.33] | 1.43 [0.75–2.05] |
| JIT | 512 | 12.25 | 13.23 | 1.08 [0.78–1.61] | 1.20 [0.55–1.58] | 1.06 [0.73–1.81] | 1.04 [0.70–1.74] |
| JIT | 1,024 | 12.82 | 15.12 | 1.25 [0.48–1.55] | 1.30 [0.59–1.65] | 1.04 [0.95–2.06] | 1.15 [0.72–1.22] |
| JIT | 4,096 | 12.68 | 12.49 | 0.98 [0.83–1.19] | 1.19 [0.70–1.98] | 1.14 [0.80–1.56] | 1.04 [0.63–2.01] |
| JIT | 16,384 | 13.81 | 13.93 | 0.92 [0.72–1.18] | 0.97 [0.89–1.02] | 0.92 [0.74–1.48] | 0.84 [0.45–1.12] |
| JIT | 65,536 | 13.54 | 12.60 | 0.96 [0.56–1.14] | 1.12 [0.46–2.26] | 0.95 [0.63–1.77] | 1.40 [0.82–3.24] |
| AOT | 20 | 14.72 | 14.12 | 0.99 [0.79–1.38] | 1.00 [0.75–1.60] | 0.91 [0.69–1.34] | 1.14 [0.54–1.42] |
| AOT | 177 | 12.90 | 13.97 | 1.08 [0.88–1.59] | 0.90 [0.59–1.47] | 0.99 [0.42–1.17] | 1.06 [0.80–1.83] |
| AOT | 256 | 12.83 | 14.38 | 1.08 [1.02–1.52] | 1.09 [0.55–1.31] | 0.97 [0.76–1.84] | 1.05 [0.79–3.68] |
| AOT | 512 | 14.55 | 13.08 | 0.93 [0.60–1.15] | 1.01 [0.81–1.37] | 0.90 [0.78–3.46] | 1.07 [0.54–1.68] |
| AOT | 1,024 | 13.95 | 16.14 | 1.11 [0.55–1.35] | 1.17 [0.70–2.66] | 0.97 [0.74–1.22] | 0.92 [0.58–1.75] |
| AOT | 4,096 | 15.43 | 13.99 | 0.90 [0.58–1.36] | 0.95 [0.79–1.21] | 0.89 [0.59–1.12] | 0.92 [0.60–1.33] |
| AOT | 16,384 | 13.54 | 13.38 | 0.87 [0.74–1.54] | 1.05 [0.81–2.24] | 1.28 [0.68–1.68] | 1.20 [0.45–5.33] |
| AOT | 65,536 | 14.07 | 13.08 | 0.96 [0.73–1.31] | 1.26 [0.54–1.76] | 0.93 [0.71–1.29] | 1.57 [0.91–2.51] |

### Full-key lookup alternatives for #145

Fixed24 is in ns/lookup. The other columns divide times by the matched
Fixed24 control. All use 4,096 probes with 25% misses. With the reverse map
needed by the operation, direct and split-direct controls use 64N bytes,
two-level controls 60N and materialized frames 68N. When scanning in
physical order with all keys, charge a further 4N to the two-level and
materialized variants. These are local layouts under a known pack handle.

| Mode | N | Fixed24, ns | Direct / F24 | SoA two-level / F24 | SoA Direct / F24 | Materialized / F24 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| JIT | 177 | 59.04 | 1.01 [0.79–1.05] | 1.07 [0.93–1.85] | 1.03 [0.74–1.87] | 0.76 [0.56–1.48] |
| JIT | 512 | 89.75 | 0.90 [0.45–1.11] | 0.84 [0.60–1.27] | 0.89 [0.38–1.26] | 0.87 [0.33–1.40] |
| JIT | 65,536 | 441.93 | 0.75 [0.21–1.40] | 0.79 [0.61–2.51] | 0.65 [0.25–3.31] | 0.90 [0.56–2.14] |
| AOT | 177 | 79.00 | 1.07 [0.50–2.10] | 1.15 [0.36–1.34] | 0.93 [0.56–1.24] | 0.91 [0.40–1.10] |
| AOT | 512 | 99.60 | 0.97 [0.78–1.43] | 0.95 [0.56–1.46] | 0.99 [0.67–1.18] | 0.92 [0.65–1.80] |
| AOT | 65,536 | 743.32 | 0.58 [0.39–0.70] | 0.45 [0.29–1.98] | 0.99 [0.33–1.72] | 0.59 [0.24–1.00] |

### Physical CRC decision

One in-memory checksum over the indicated domain. Metadata rows use
N = 177 and 65,536. The last 104 bytes include 96 CRC-covered bytes.

| Mode | CRC32C | bytes | Portable, µs | SSE4.2, µs | SSE4.2 / portable |
| --- | ---: | ---: | ---: | ---: | ---: |
| JIT | tail | 96 | 0.308 | 0.014 | 0.048 [0.032–0.062] |
| JIT | metadata | 10,684 | 41.207 | 1.714 | 0.049 [0.034–0.064] |
| JIT | metadata | 3,932,224 | 12,950.351 | 608.913 | 0.046 [0.029–0.078] |
| JIT | frame | 16,384 | 59.798 | 2.734 | 0.052 [0.035–0.062] |
| JIT | frame | 65,536 | 221.383 | 11.962 | 0.051 [0.032–0.067] |
| JIT | frame | 262,144 | 985.982 | 44.962 | 0.048 [0.028–0.061] |
| AOT | tail | 96 | 0.350 | 0.013 | 0.036 [0.028–0.062] |
| AOT | metadata | 10,684 | 38.757 | 1.870 | 0.048 [0.040–0.068] |
| AOT | metadata | 3,932,224 | 19,281.052 | 739.345 | 0.042 [0.028–0.080] |
| AOT | frame | 16,384 | 58.727 | 2.717 | 0.048 [0.015–0.067] |
| AOT | frame | 65,536 | 258.667 | 11.402 | 0.045 [0.035–0.049] |
| AOT | frame | 262,144 | 949.266 | 41.607 | 0.046 [0.029–0.055] |

Retain CRC32C over exact stored bytes, metadata CRC before any payload
access and tail CRC before index allocation. They provide distinct checks
on ranges that are read independently. Hardware and portable results
agree. Keep acceleration opt-in. The independent logical digest and full
physical SHA-256 remain necessary.

### File geometry and the cost of opening an index

Measured on the 268,435,456-byte synthetic mixed stream (2,409 CDC chunks).
The two suites and both engines produced the following sizes. P0 and v1
Raw have identical pack counts and maximum N at every target. The two
v1 policies each have 144,540 wire-index bytes across the set. P0 has
163,812. Each v1 open reads exactly 104 bytes of suffix, 64 of header and
60N of tables. The last columns sum the observed open bytes across the
corresponding files, without reading payload.

| Target MiB | Raw packs / max N | P0 bytes | v1 Raw bytes | Mixed packs / max N | v1 L3 bytes | Raw open B | Mixed open B |
|---:|---:|---:|---:|---:|---:|---:|---:|
| 16 | 17 / 175 | 268,602,124 | 268,582,852 | 8 / 334 | 130,745,122 | 147,396 | 145,884 |
| 32 | 9 / 348 | 268,600,780 | 268,581,508 | 4 / 644 | 130,744,450 | 146,052 | 145,212 |
| 64 | 5 / 612 | 268,600,108 | 268,580,836 | 2 / 1,263 | 130,744,114 | 145,380 | 144,876 |
| 128 | 3 / 1,226 | 268,599,772 | 268,580,500 | 1 / 2,409 | 130,743,946 | 145,044 | 144,708 |

**Attribution.** Fixed24 saved exactly 19,272 bytes per Raw set. At
32 MiB this is 0.007175% of the P0 physical bytes. L3 selected 1,628
zstd and 781 Raw frames. Stored payload was 130,599,238 bytes. The
additional reduction relative to v1 Raw at 32 MiB was 137,836,218
payload bytes plus 840 from five fewer fixed headers and tails (51.32%
combined). In the density stress, the 65,537 eight-byte entries split
at [65,536, 1] and the same width change saved 524,296 of 4,981,148
bytes (10.53%). That distribution is deliberately atypical.

### Remote range model for #148

Every ordered probe stream requests 111,427,341 logical bytes in 1,024
single-frame reads on mixed. Raw fetches the same number of payload bytes,
L3 fetches 55,658,737, including 665 zstd frames producing 82,626,089
logical bytes. Total decoded or directly checked logical bytes divided by
requested bytes are 1.0 in both lanes. The first pair reports measured
read calls for opening all packs. The next pairs are **modelled** requests
and bytes with known lengths and no previous opens. Charge three ranges
and 168 + 60N bytes once per touched pack and one exact interval per query.
This excludes retries, coalescing, caching and protocol overhead. No WAN
latency or S3 throughput was measured.

| Target MiB | Raw calls | L3 calls | Raw requests | L3 requests | Raw bytes | L3 bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 16 | 51 | 24 | 1,075 | 1,048 | 111,574,737 | 55,804,621 |
| 32 | 27 | 12 | 1,051 | 1,036 | 111,573,393 | 55,803,949 |
| 64 | 15 | 6 | 1,039 | 1,030 | 111,572,721 | 55,803,613 |
| 128 | 9 | 3 | 1,033 | 1,027 | 111,572,385 | 55,803,445 |

### Full file paths at 32 MiB on mixed

Write and direct ingest use logical GiB/s. Restore includes a SHA-256
sink and uses logical GiB/s. Verify and rebuild use physical GiB/s. Write
includes finalize, whose total across the pack set also appears separately.
Each reported p50 and p95 is the median of per-process nearest-rank
quantiles over 1,024 **individual** warm verified reads. The sample clock
cost is subtracted. These are different from lookup-only batches.

| Mode | Suite | Lane | Write | Finalize, ms | Ingest | p50, µs | p95, µs | Restore | Verify | Rebuild |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| JIT | BLAKE3 | p0 | 0.062 | 10.9 | 0.037 | 473.3 | 2,579.9 | 0.121 | 0.118 | 0.113 |
| JIT | BLAKE3 | raw | 0.068 | 17.8 | 0.034 | 396.4 | 2,244.2 | 0.108 | 0.124 | 0.135 |
| JIT | BLAKE3 | z3 | 0.055 | 19.3 | 0.034 | 311.5 | 1,264.1 | 0.142 | 0.096 | 0.111 |
| JIT | BLAKE3 | rawh | 0.121 | 15.6 | 0.070 | 97.3 | 674.8 | 0.318 | 0.367 | 0.434 |
| JIT | BLAKE3 | z3h | 0.064 | 17.8 | 0.046 | 165.1 | 913.3 | 0.216 | 0.170 | 0.156 |
| JIT | SHA-256 | p0 | 0.057 | 8.7 | 0.038 | 567.4 | 3,040.0 | 0.102 | 0.119 | 0.108 |
| JIT | SHA-256 | raw | 0.058 | 15.9 | 0.029 | 468.7 | 3,067.1 | 0.097 | 0.113 | 0.135 |
| JIT | SHA-256 | z3 | 0.050 | 14.0 | 0.033 | 444.3 | 2,215.2 | 0.118 | 0.068 | 0.078 |
| JIT | SHA-256 | rawh | 0.084 | 15.5 | 0.049 | 145.9 | 1,122.0 | 0.304 | 0.334 | 0.268 |
| JIT | SHA-256 | z3h | 0.052 | 15.0 | 0.035 | 248.8 | 1,524.3 | 0.164 | 0.107 | 0.120 |
| AOT | BLAKE3 | p0 | 0.055 | 7.6 | 0.038 | 544.5 | 2,700.7 | 0.095 | 0.099 | 0.104 |
| AOT | BLAKE3 | raw | 0.069 | 4.8 | 0.030 | 456.7 | 2,080.1 | 0.120 | 0.124 | 0.138 |
| AOT | BLAKE3 | z3 | 0.051 | 3.4 | 0.031 | 413.7 | 1,937.9 | 0.130 | 0.078 | 0.077 |
| AOT | BLAKE3 | rawh | 0.090 | 4.9 | 0.056 | 141.1 | 1,143.3 | 0.227 | 0.337 | 0.341 |
| AOT | BLAKE3 | z3h | 0.062 | 3.2 | 0.039 | 218.9 | 1,333.9 | 0.213 | 0.148 | 0.142 |
| AOT | SHA-256 | p0 | 0.050 | 6.4 | 0.041 | 499.3 | 2,553.7 | 0.106 | 0.111 | 0.130 |
| AOT | SHA-256 | raw | 0.060 | 2.9 | 0.028 | 486.2 | 2,415.3 | 0.100 | 0.126 | 0.111 |
| AOT | SHA-256 | z3 | 0.045 | 3.2 | 0.030 | 411.4 | 2,244.8 | 0.118 | 0.076 | 0.080 |
| AOT | SHA-256 | rawh | 0.084 | 3.8 | 0.054 | 132.1 | 1,146.6 | 0.257 | 0.342 | 0.336 |
| AOT | SHA-256 | z3h | 0.054 | 3.3 | 0.033 | 257.3 | 1,755.4 | 0.149 | 0.132 | 0.150 |

Paired elapsed times for the same mixed stream.

| Mode | Suite | Pair | Write | Ingest | p95 | Verify | Rebuild |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| JIT | BLAKE3 | raw/p0 | 0.81 [0.66–1.18] | 1.07 [0.92–1.53] | 0.89 [0.55–1.82] | 1.06 [0.64–1.66] | 0.96 [0.65–1.12] |
| JIT | BLAKE3 | z3/raw | 1.35 [1.02–1.56] | 1.07 [0.72–1.11] | 0.52 [0.23–1.22] | 0.63 [0.39–0.76] | 0.55 [0.27–1.00] |
| JIT | BLAKE3 | rawh/raw | 0.63 [0.45–0.67] | 0.47 [0.34–0.59] | 0.31 [0.12–0.43] | 0.31 [0.15–0.59] | 0.30 [0.17–0.67] |
| JIT | BLAKE3 | z3h/rawh | 1.86 [1.52–2.57] | 1.72 [0.99–2.09] | 1.58 [0.97–1.86] | 1.10 [0.63–1.97] | 1.19 [0.70–1.95] |
| JIT | SHA-256 | raw/p0 | 1.01 [0.83–1.25] | 1.36 [1.19–1.51] | 1.11 [0.45–1.80] | 1.00 [0.70–1.36] | 0.87 [0.55–1.19] |
| JIT | SHA-256 | z3/raw | 1.12 [0.91–1.62] | 0.84 [0.65–1.08] | 0.78 [0.39–1.65] | 0.80 [0.73–1.16] | 0.79 [0.68–0.97] |
| JIT | SHA-256 | rawh/raw | 0.72 [0.49–0.95] | 0.57 [0.45–0.71] | 0.29 [0.15–1.12] | 0.37 [0.31–1.04] | 0.52 [0.34–0.78] |
| JIT | SHA-256 | z3h/rawh | 1.53 [1.22–2.59] | 1.28 [1.17–2.04] | 1.09 [0.82–3.82] | 1.29 [0.58–2.43] | 1.21 [0.41–2.04] |
| AOT | BLAKE3 | raw/p0 | 0.77 [0.60–1.08] | 1.32 [1.20–1.83] | 0.76 [0.62–0.94] | 0.83 [0.72–0.99] | 0.82 [0.70–1.02] |
| AOT | BLAKE3 | z3/raw | 1.32 [0.81–1.71] | 1.02 [0.55–1.30] | 0.91 [0.56–1.07] | 0.75 [0.46–0.85] | 0.79 [0.53–0.98] |
| AOT | BLAKE3 | rawh/raw | 0.67 [0.56–1.05] | 0.51 [0.44–0.59] | 0.48 [0.44–0.74] | 0.37 [0.25–0.43] | 0.38 [0.28–0.54] |
| AOT | BLAKE3 | z3h/rawh | 1.52 [1.15–2.78] | 1.47 [1.21–1.95] | 1.12 [0.50–2.21] | 1.11 [0.80–1.55] | 1.17 [0.70–1.37] |
| AOT | SHA-256 | raw/p0 | 0.91 [0.46–1.14] | 1.43 [1.17–1.88] | 1.04 [0.64–1.38] | 0.99 [0.78–1.19] | 1.12 [0.88–1.24] |
| AOT | SHA-256 | z3/raw | 1.41 [0.70–1.73] | 0.96 [0.75–1.46] | 0.77 [0.46–1.23] | 0.76 [0.37–0.88] | 0.63 [0.48–1.06] |
| AOT | SHA-256 | rawh/raw | 0.76 [0.45–0.92] | 0.50 [0.38–0.86] | 0.40 [0.23–0.59] | 0.37 [0.32–0.40] | 0.36 [0.17–0.49] |
| AOT | SHA-256 | z3h/rawh | 1.63 [1.09–2.53] | 1.56 [1.27–2.25] | 1.69 [1.11–2.57] | 1.20 [0.84–1.92] | 0.95 [0.84–4.22] |

### Open, direct access and mapped views

Mixed, BLAKE3, 32 MiB. First set is first access to the full pack set by
the application. Warm suffix, structural open (including suffix), allocated
bytes at open, ordinal and full-key lookups are means per operation within
a calibrated batch. The last two columns compare mmap against positional
FileStream access on the same files. The cache treatment is per file.
A page-cold start says nothing about the device cache.

| Mode | Lane | First set, ms | Tail, µs | Open, µs | Open alloc, B | Ordinal, ns | Lookup, ns | mmap / file p95 | mmap / file open |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| JIT | raw | 13.99 | 18.35 | 231.30 | 18,730 | 61.77 | 125.96 | 1.11 [0.55–1.76] | 0.47 [0.33–1.06] |
| JIT | z3 | 5.22 | 14.13 | 437.36 | 40,150 | 48.34 | 100.21 | 1.51 [0.75–2.01] | 0.40 [0.17–1.68] |
| JIT | rawh | 16.74 | 7.71 | 56.82 | 18,733 | 54.17 | 97.38 | 1.37 [0.70–1.78] | 0.24 [0.09–0.48] |
| JIT | z3h | 7.97 | 12.42 | 114.21 | 40,148 | 63.15 | 128.36 | 1.04 [0.58–2.10] | 0.30 [0.09–3.28] |
| AOT | raw | 11.30 | 8.57 | 209.81 | 18,731 | 61.93 | 110.68 | 1.05 [0.76–1.50] | 0.34 [0.05–0.72] |
| AOT | z3 | 5.17 | 6.97 | 447.26 | 40,149 | 54.61 | 134.86 | 0.85 [0.76–1.05] | 0.34 [0.19–0.85] |
| AOT | rawh | 16.33 | 7.68 | 39.85 | 18,733 | 60.81 | 108.69 | 1.17 [0.35–1.49] | 0.25 [0.04–0.47] |
| AOT | z3h | 9.80 | 13.48 | 57.26 | 40,148 | 63.56 | 97.14 | 0.99 [0.51–1.33] | 0.35 [0.05–0.53] |

### Encoded transfer versus decode and re-encode

Mixed at 32 MiB. Source, transfer and destination verification times
refer to the copy lane. GiB/s uses stored bytes over transfer-only time.
The two ratios compare the transfer step and then all three phases against
their re-encoding counterparts. Each total was formed before aggregation.

| Mode | Suite | Lane | Source, ms | Copy, ms | Verify, ms | Copy, GiB/s | Recode, GiB/s | Write ratio | Total ratio |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| JIT | BLAKE3 | raw | 2,146.0 | 4,194.7 | 1,734.9 | 0.060 | 0.057 | 0.96 [0.81–1.55] | 1.00 [0.91–1.58] |
| JIT | BLAKE3 | z3 | 1,498.3 | 2,033.6 | 1,327.4 | 0.060 | 0.021 | 0.35 [0.30–0.49] | 0.62 [0.50–0.71] |
| JIT | BLAKE3 | rawh | 931.4 | 1,499.7 | 566.2 | 0.167 | 0.181 | 1.10 [0.78–1.39] | 1.14 [1.03–1.40] |
| JIT | BLAKE3 | z3h | 891.6 | 765.1 | 751.3 | 0.159 | 0.028 | 0.18 [0.11–0.24] | 0.43 [0.28–0.47] |
| JIT | SHA-256 | raw | 2,420.6 | 4,696.8 | 2,213.7 | 0.053 | 0.044 | 0.79 [0.76–1.22] | 0.91 [0.79–1.33] |
| JIT | SHA-256 | z3 | 1,540.7 | 2,134.0 | 1,596.3 | 0.057 | 0.019 | 0.37 [0.24–0.45] | 0.59 [0.43–0.77] |
| JIT | SHA-256 | rawh | 1,195.1 | 1,637.2 | 861.7 | 0.153 | 0.104 | 0.65 [0.43–0.95] | 0.90 [0.65–1.09] |
| JIT | SHA-256 | z3h | 1,324.1 | 1,016.4 | 907.5 | 0.120 | 0.022 | 0.19 [0.17–0.22] | 0.46 [0.36–0.55] |
| AOT | BLAKE3 | raw | 2,287.6 | 4,260.4 | 2,287.7 | 0.059 | 0.053 | 0.88 [0.71–1.06] | 0.99 [0.86–1.18] |
| AOT | BLAKE3 | z3 | 1,582.2 | 1,936.6 | 1,464.4 | 0.063 | 0.017 | 0.29 [0.25–0.34] | 0.49 [0.44–0.53] |
| AOT | BLAKE3 | rawh | 1,041.3 | 1,302.6 | 771.7 | 0.192 | 0.149 | 0.83 [0.42–1.13] | 0.97 [0.63–1.21] |
| AOT | BLAKE3 | z3h | 1,046.6 | 658.1 | 926.4 | 0.185 | 0.028 | 0.16 [0.10–0.22] | 0.43 [0.33–0.54] |
| AOT | SHA-256 | raw | 2,391.4 | 4,024.6 | 2,234.9 | 0.062 | 0.049 | 0.84 [0.75–1.11] | 0.93 [0.83–1.20] |
| AOT | SHA-256 | z3 | 1,648.8 | 2,092.7 | 1,541.4 | 0.058 | 0.019 | 0.32 [0.26–0.48] | 0.55 [0.47–0.73] |
| AOT | SHA-256 | rawh | 1,087.1 | 1,398.6 | 790.4 | 0.180 | 0.114 | 0.66 [0.49–0.94] | 0.88 [0.68–1.24] |
| AOT | SHA-256 | z3h | 1,074.1 | 855.8 | 1,084.1 | 0.142 | 0.024 | 0.18 [0.10–0.20] | 0.40 [0.31–0.45] |

### Stress and dense rebuild

BLAKE3 at 32 MiB, portable CRC32C. Incompressible and very small
objects can incur compression attempts without any compressed output.

| Mode | Case | Raw, bytes | L3, bytes | Zstd frames | Raw p95, µs | L3 p95, µs | L3 / Raw Write | L3 / Raw p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| JIT | low-entropy | 16,781,344 | 34,028 | 66 | 4,485.39 | 1,516.83 | 0.27 [0.17–0.45] | 0.38 [0.23–0.74] |
| JIT | incompressible | 16,790,464 | 16,790,464 | 0 | 1,129.13 | 1,382.86 | 0.90 [0.47–1.52] | 1.27 [0.88–2.42] |
| JIT | tiny-final | 3,962,034 | 8,002 | 16 | 3,651.90 | 2,146.18 | 0.43 [0.20–0.96] | 0.52 [0.35–1.21] |
| JIT | dense | 4,456,852 | 4,456,852 | 0 | 44.70 | 13.38 | 1.35 [0.63–3.46] | 0.57 [0.12–1.74] |
| AOT | low-entropy | 16,781,344 | 34,028 | 66 | 3,567.32 | 2,544.84 | 0.38 [0.11–0.65] | 0.65 [0.50–0.92] |
| AOT | incompressible | 16,790,464 | 16,790,464 | 0 | 1,708.89 | 1,710.58 | 1.72 [0.74–2.67] | 0.80 [0.54–1.38] |
| AOT | tiny-final | 3,962,034 | 8,002 | 16 | 3,244.42 | 1,839.92 | 0.46 [0.28–1.11] | 0.69 [0.39–0.87] |
| AOT | dense | 4,456,852 | 4,456,852 | 0 | 16.40 | 12.95 | 1.53 [0.62–3.10] | 1.19 [0.21–2.42] |

Detailed density case. The first two times are rebuild wall time for
the entire two-pack set. CPU and allocations are process-wide for that
step, including async continuations.

| Mode | Suite | P0, ms | v1, ms | Rebuild v1/P0 | Verify v1/P0 | P0 CPU, ms | v1 CPU, ms | v1 alloc MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| JIT | BLAKE3 | 174.7 | 652.9 | 4.27 [2.13–7.51] | 1.64 [1.31–2.40] | 198.5 | 1,205.2 | 68.8 |
| JIT | SHA-256 | 309.6 | 961.4 | 3.62 [2.11–4.62] | 1.57 [1.25–2.45] | 337.1 | 1,724.9 | 73.2 |
| AOT | BLAKE3 | 244.9 | 625.5 | 2.19 [1.49–3.51] | 1.57 [0.93–2.94] | 258.9 | 963.3 | 68.8 |
| AOT | SHA-256 | 309.8 | 789.0 | 2.40 [1.85–4.03] | 1.50 [1.14–2.02] | 328.9 | 1,151.5 | 73.3 |

### Memory accounting

BLAKE3, 32 MiB, MiB throughout. Allocation deltas are all-thread totals.
Working sets are snapshots of the reported **process** peak. The last
column is the largest final observation across six processes. Mapped pages
are included when that control is enabled. Never subtract peak snapshots
to claim the memory cost of one operation. In 71 of 384 JIT path workers
and 53 of 384 NativeAOT workers, the last OS estimate was lower than
an earlier sample (by up to 1,028,096 and 651,264 bytes respectively).
Across all phases and paths the largest observations were 333,770,752
and 306,507,776 bytes. See `counts.py` for the separate maxima.

| Mode | Case | Lane | Write alloc | Verify alloc | Rebuild alloc | RSS write | RSS before rebuild | RSS rebuild | Max final RSS |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| JIT | mixed | raw | 3.9 | 3.4 | 4.7 | 60.1 | 313.4 | 313.4 | 315.2 |
| JIT | mixed | z3 | 3.6 | 3.2 | 4.5 | 60.1 | 186.3 | 186.3 | 188.6 |
| JIT | dense | p0 | 25.3 | 23.6 | 62.4 | 57.7 | 94.8 | 105.7 | 125.5 |
| JIT | dense | raw | 15.3 | 34.4 | 68.8 | 60.7 | 94.4 | 120.7 | 137.3 |
| AOT | mixed | raw | 4.4 | 3.4 | 4.7 | 35.3 | 286.5 | 286.5 | 292.3 |
| AOT | mixed | z3 | 3.6 | 3.2 | 4.5 | 36.2 | 161.2 | 161.2 | 163.3 |
| AOT | dense | p0 | 25.3 | 23.6 | 62.4 | 35.1 | 70.3 | 80.4 | 101.0 |
| AOT | dense | raw | 15.3 | 34.5 | 68.8 | 36.8 | 69.2 | 100.1 | 112.1 |

At N = 65,536 the v1 writer charged 6,356,992 bytes at high water,
including the 64 KiB batch and both arrays during growth. Its in-place sort
does not require another N-row array. The largest structural index used
4,194,472 bytes including the inverse map and 168 fixed bytes. The two
dense packs together used 4,194,704 bytes. The dense Raw verification
payload array needed eight bytes. The largest measured simultaneous
candidate scratch backing arrays across path workers used 692,160 bytes.
The measured inputs top out at 256 KiB per object. Separate tests cover
16 MiB. See §7.1 of the candidate for the bounds, growth and exclusions.

### New A2.4d replay and the binary holdout

L3 single-chunk control, zero minimum savings, bytes. Raw and Stored
exclude the pack index. Columns 68N and 60N include all fixed sections.
The first two savings percentages use their own matching Raw denominators.
The last keeps P0 as denominator when changing the candidate to 60N.
The archive also contains L1, L6, L9 and grouped controls. Only L1 and
L3 have actual Pack v1 size lanes. All 36 L1/L3 image sizes per engine
match their 60N model, including incompressible fallbacks. The new binary set has 21 chunks and 1,392,640 raw bytes
(SHA-256 prefix `dde75e806b67`). The historical 20-chunk set had
1,291,776 bytes (`2db553de730e`). Group controls
account for 32 additional bytes per group where group count differs from
frame count. Grouping has no Pack v1 representation.

| Workload | N | Raw | Stored | 68N | 60N | Actual v1 | Δ68, % | Δ60, % | Δ60/P0, % |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| code-text-cal | 126 | 9,936,364 | 682,362 | 691,098 | 690,090 | 690,090 | 93.0509 | 93.0603 | 93.0610 |
| code-text-holdout | 156 | 12,582,912 | 856,963 | 867,739 | 866,491 | 866,491 | 93.1097 | 93.1190 | 93.1196 |
| managed-binary-cal | 124 | 8,614,868 | 4,197,489 | 4,206,089 | 4,205,097 | 4,205,097 | 51.2251 | 51.2310 | 51.2366 |
| managed-binary-holdout | 177 | 12,582,912 | 6,207,583 | 6,219,787 | 6,218,371 | 6,218,371 | 50.6175 | 50.6232 | 50.6287 |
| game-asset-mixed-cal | 82 | 7,622,174 | 5,733,161 | 5,738,905 | 5,738,249 | 5,738,249 | 24.7645 | 24.7666 | 24.7731 |
| game-asset-mixed-holdout | 71 | 6,892,642 | 5,362,561 | 5,367,557 | 5,366,989 | 5,366,989 | 22.1827 | 22.1845 | 22.1909 |
| incompressible-ctrl-cal | 99 | 8,298,844 | 8,298,844 | 8,305,744 | 8,304,952 | 8,304,952 | 0.0000 | 0.0000 | 0.0095 |
| incompressible-ctrl-holdout | 66 | 5,418,892 | 5,418,892 | 5,423,548 | 5,423,020 | 5,423,020 | 0.0000 | 0.0000 | 0.0097 |
| real-dotnet-bins | 21 | 1,392,640 | 550,426 | 552,022 | 551,854 | 551,854 | 60.4068 | 60.4141 | 60.4189 |

Separate paired comparisons at 32 MiB with the **500 bps** policy
and SSE4.2. Holdout is synthetic managed-binary-holdout. The .NET row is
the fresh binary aggregate. At a given suite and corpus the query streams
are identical across lanes.

| Mode | Suite | Case | Raw p95, µs | L3 p95, µs | L3 / Raw p50 | L3 / Raw p95 | L3 / Raw Write |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| JIT | BLAKE3 | Holdout | 623.8 | 1,106.7 | 2.97 [2.44–3.52] | 1.64 [1.13–5.00] | 3.09 [2.10–4.12] |
| JIT | BLAKE3 | .NET | 497.9 | 904.1 | 3.22 [2.48–3.67] | 2.29 [0.83–4.12] | 2.48 [1.39–4.13] |
| JIT | SHA-256 | Holdout | 1,325.0 | 985.4 | 2.01 [1.66–2.39] | 0.97 [0.60–1.48] | 3.68 [3.19–4.75] |
| JIT | SHA-256 | .NET | 984.2 | 1,263.5 | 2.68 [1.91–3.31] | 1.31 [0.68–2.76] | 2.34 [0.82–3.97] |
| AOT | BLAKE3 | Holdout | 924.1 | 1,099.8 | 2.45 [1.55–2.91] | 1.46 [0.92–3.04] | 2.96 [0.69–4.79] |
| AOT | BLAKE3 | .NET | 601.1 | 1,284.3 | 2.40 [1.75–5.27] | 2.18 [0.72–6.31] | 3.31 [1.26–4.14] |
| AOT | SHA-256 | Holdout | 522.6 | 1,199.7 | 2.68 [2.45–3.35] | 2.17 [1.68–4.04] | 2.98 [1.43–4.36] |
| AOT | SHA-256 | .NET | 658.6 | 1,226.8 | 2.61 [2.05–4.93] | 2.10 [1.13–10.87] | 3.87 [2.31–8.36] |

On the first largest frame of managed-binary-holdout (228,962 raw bytes,
BLAKE3), time the preloaded CRC, raw identity check and complete verification
with fresh versus reused decoder context. The CRC and key columns are
isolated controls and are not additive components of measured request p95.

| Mode | Lane | Stored, B | CRC, µs | ChunkId, µs | Fresh, µs | Reused, µs | Reused / fresh |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| JIT | rawh | 228,962 | 43.95 | 69.97 | 79.35 | 72.24 | 0.98 [0.85–1.83] |
| JIT | z1h | 95,250 | 14.70 | 69.42 | 515.25 | 348.10 | 0.70 [0.44–1.02] |
| JIT | z3h | 94,661 | 13.41 | 71.27 | 384.02 | 449.47 | 1.09 [0.78–2.32] |
| AOT | rawh | 228,962 | 37.95 | 205.73 | 185.28 | 198.10 | 0.97 [0.71–1.24] |
| AOT | z1h | 95,250 | 17.88 | 204.45 | 631.69 | 610.09 | 1.10 [0.68–1.33] |
| AOT | z3h | 94,661 | 14.54 | 213.00 | 601.51 | 631.93 | 1.04 [0.92–1.14] |

## Interpretation and follow-up

The deterministic projection matched for 463 scheduled records,
28 inputs and 162 replay images per engine. Access totals
include the extra checks in the size lanes. Timed distributions exclude
those lanes. Each access sample is one read method in one path process.
The stream counters measure application reads independently of OS calls.

| Per full run | JIT | NativeAOT |
|---|---:|---:|
| Repeated-path probes | 516,096 | 516,096 |
| Additional probes in size checks | 4,608 | 4,608 |
| All access samples | 576 | 576 |
| Page-cold at first open | 576 | 576 |
| Fully resident after preloading | 576 | 576 |
| Extra suffix calls in the counting stream | 0 | 0 |
| Extra structural-open calls | 0 | 0 |
| Copy steps | 120 | 120 |
| Copied frames | 122,760 | 122,760 |
| Copied bytes | 9,908,110,476 | 9,908,110,476 |
| Source codec decodes | 43,824 | 43,824 |
| Transfer codec calls | 0 | 0 |
| Destination codec decodes | 43,824 | 43,824 |

The following paired elapsed-time ratios are JIT then NativeAOT.

* **Width.** 39 of 40 and 39 of 40 width-only ranges include one.
  The byte reduction is exact. The controls do not establish a general
  lookup or decode advantage.
* **Mixed file path.** On BLAKE3 at 32 MiB, accelerated versus portable
  Raw write took 0.63× [0.45–0.67] and 0.67× [0.56–1.05]. The SHA-256 Raw
  candidate/P0 ingest ratios were 1.36× [1.19–1.51] and 1.43× [1.17–1.88].
  They include different flush, readback and installation guarantees.
* **Transfer.** Total copy versus re-encode on the same BLAKE3 input,
  portable CRC and L3 took 0.62× [0.50–0.71] and 0.49× [0.44–0.53]. For
  Raw, preparing the stronger source binding can cost more than the work
  saved. A successful transfer does not remove either verification.
* **Holdout.** With accelerated CRC, the BLAKE3 L3/Raw p95 ratios on the
  synthetic binary holdout were 1.64× [1.13–5.00] and 1.46× [0.92–3.04]. The
  separate tiny-final BLAKE3 v1 Raw/P0 restore ratios were 1.23× [1.13–1.30] and 0.91× [0.40–1.51].

### Scope of the observed performance signals

* **Lookup controls.** The two isolated width exceptions were JIT
  full-key scan at 16,384 (0.905× [0.703–0.971]) and NativeAOT decode
  at 256 (1.078× [1.024–1.516]). They occurred in different cells and
  directions. No full-key lookup range excluded one. A direct 60-byte
  row at 65,536 returned the full record in 0.578× [0.388–0.701] on
  NativeAOT but 0.747× [0.209–1.398] on JIT. SoA direct JIT full-key
  traversal cost 1.820× [1.031–20.170]. The large dispersion and the
  need for a reverse map matter for #145. At 65,536 on NativeAOT the
  direct layout metadata scan was 7.30× [4.55–9.82] of Fixed24.
* **Mapped views.** At the first page-cold open including view setup,
  the mmap/file median was above one in every cell. Ranges were entirely
  above one in 14 of 20 JIT and 13 of 20 NativeAOT cells. Mixed BLAKE3
  accelerated Raw gave 11.32× [1.77–40.90] and 6.44× [3.25–9.58]. All 20 mmap/file ranges per engine favored mmap
  on warm suffix access. For warm structural opens the counts were 14
  JIT and 17 NativeAOT. Only 3 and 1 of 20 p95 ranges favored mmap and
  the rest included one. The process also maps payload pages during
  restore. Keep positional I/O as the candidate file path. The cache
  checks use per-file eviction plus Linux residency inspection before
  access and again after reading each file in full.
* **Compression.** All eight L3/Raw p50 ranges over two binary sets,
  two suites and two engines exceeded one with CRC acceleration. The
  historical BLAKE3 holdout p95 factor 2.22 lies inside both new ranges.
  This does not reproduce the original Windows result on a matched host.
  On preloaded BLAKE3 holdout bytes the L3 CRC cost falls while full
  verification rises. Reusing the decoder has inconclusive ratios in
  both engines. Profile decode on the target host before adopting defaults.
  For Raw itself the JIT accelerated BLAKE3 copy total was 1.145×
  [1.028–1.405] of re-encode. Avoid assuming that copy always wins.
  In each engine all 12 compressed-lane ranges favored the copy step
  alone. Ten still did with both verifications included.

### Additional paired diagnostics

These additional v1 Raw/P0 ratios at 32 MiB were computed post hoc
from the same six pairs with `counts.py`. The P0 ordinal control indexes
an already extracted array. The candidate reads and widens a record
from the verified index on each access. See the [production lookup
control](../../../tools/repository-pack-v1-bench/PathReads.cs#L112-L133).

| Mode | Workload | Suite | Ordinal | Verify allocation | Rebuild allocation | Rebuild CPU |
|---|---|---|---:|---:|---:|---:|
| JIT | mixed | BLAKE3 | 2.31 [1.44–3.27] | 2.74 [2.72–2.80] | 1.50 [1.49–1.50] | 0.91 [0.62–1.06] |
| JIT | mixed | SHA-256 | 3.19 [2.09–4.72] | 2.55 [2.52–2.61] | 1.47 [1.44–1.48] | 0.83 [0.53–1.10] |
| JIT | dense | BLAKE3 | 2.95 [1.21–3.75] | 1.46 [1.45–1.46] | 1.10 [1.10–1.10] | 5.94 [4.72–10.78] |
| JIT | dense | SHA-256 | 2.53 [2.45–3.05] | 1.38 [1.37–1.39] | 1.09 [1.09–1.09] | 5.74 [3.44–7.77] |
| AOT | mixed | BLAKE3 | 2.05 [1.25–2.98] | 2.75 [2.72–2.76] | 1.50 [1.49–1.52] | 0.82 [0.68–1.00] |
| AOT | mixed | SHA-256 | 2.10 [1.61–6.55] | 2.53 [2.43–2.55] | 1.47 [1.46–1.48] | 1.08 [0.86–1.21] |
| AOT | dense | BLAKE3 | 2.09 [1.18–4.25] | 1.46 [1.46–1.46] | 1.10 [1.10–1.10] | 3.38 [2.07–4.96] |
| AOT | dense | SHA-256 | 2.34 [1.34–5.39] | 1.39 [1.38–1.39] | 1.09 [1.09–1.10] | 3.55 [2.37–5.84] |

At N = 177 the materialized ordinal control cost 0.693× [0.512–0.814]
on JIT and 0.501× [0.378–0.858] on NativeAOT for 8N additional
bytes. On JIT BLAKE3 mixed, changing from 17 to 3 Raw packs changed
candidate Verify allocation totals from 5.43 to 1.87 MiB. This is
consistent with allocating scratch per pack. Test bounded scratch reuse
across packs and transient materialization for repeated access separately.
Cumulative allocations and maximum live capacity measure different things.

### Density regression for #144

The smallest reproducer in this matrix uses 65,537 distinct eight-byte
Raw objects, BLAKE3, a 32 MiB target and portable CRC. The first file hits the count ceiling.
The second has one frame. Total payload is only 524,296 bytes.
Rebuild v1/P0 took 4.27× [2.13–7.51] and 2.19× [1.49–3.51]. The SHA-256
control and verification costs are in the density table above. This
stress case does not estimate normal CDC density.

A separate **post-hoc counts-only** run `REPO-PACK-001/RUN-20261230-004-7c64e7d-linux-x64` used
the JIT binary from 001. [Script](data/REPO-PACK-001-20261230-001/trace_dense.py) and
[raw run-length-encoded read extents](data/REPO-PACK-001-20261230-001/dense.json)
identify the exact inputs, binaries and commands. The trace covers the
last verify and rebuild opens of the two owned files. Returned bytes
include any rereads. File status calls are separate from data reads.
No trace timings are used.

| Step | Lane | pread64 | 8-byte requests | Bytes returned | Status calls |
|---|---|---:|---:|---:|---:|
| verify | P0 | 65,612 | 65,537 | 4,981,148 | 6 |
| verify | v1 | 65,543 | 65,537 | 4,456,852 | 131,082 |
| rebuild | P0 | 106 | 0 | 4,997,652 | 8 |
| rebuild | v1 | 65,543 | 65,537 | 4,456,852 | 131,082 |

[P0 rebuild](../../../src/ChunkShift.Repository/RawPackRebuilder.cs#L70-L80)
uses a 16 KiB sequential buffer. [Candidate rebuild](../../../src/ChunkShift.Repository/Packs/PackRebuilder.cs#L60-L88)
uses the same [full frame loop](../../../src/ChunkShift.Repository/Packs/PackIndex.cs#L163-L190)
as verification. It checks length on either side of each exact
[positional read](../../../src/ChunkShift.Repository/Packs/PackReader.cs#L35-L44).
Additional structural checks, dictionary work and location ordering can
also contribute. The counts isolate the small-read pattern. They cannot
assign a fraction of CPU or wall time to any one cause.

**Proposed experiment for review.** Try bounded read-ahead of adjacent
ranges only for a full pass. Preserve length checks, frame CRCs, decoded
identity, SHA-256 in physical order, cancellation and all scratch limits.
Keep the single-frame API exact. Separately test ordering pack groups
by PackId while preserving ordinals within each group. Rerun the dense
pair and normal CDC controls on the target device. A model with exactly 64 KiB reads and no short returns predicts nine
payload reads across these two files and six metadata reads. This
estimate says nothing about CPU, file status calls, or observed speed.
No such optimization is used by the measured implementation.

## Exclusions and evidence integrity

* The full NativeAOT run `REPO-PACK-001/RUN-20261230-002-7c64e7d-linux-x64`
  lost its session after 305 of 463 workers. The incomplete schedule
  violates the audit rule. No partial observation entered a median or a
  ratio. Its manifest SHA-256 was
  `2bcec654a0e15e757b9e7ddd98bffafb42bf9c0a3066305966a415fd941c0e69`,
  the incomplete archive SHA-256 was
  `9a8ed6027b040d2228bc915627c0075c22920127f3a89bb17f6e59a71fb60bdd`.
  Run 003 repeated the complete schedule from the beginning.
* Pre-qualification smoke runs 901 through 909 on development revisions
  were for wiring and correctness only. Run 907 on `047b497` stopped at
  MSB4166 before timing. A single MSBuild node with build servers disabled
  succeeded. Cold runs, short batches and outliers in 001 and 003 remain
  in their original lanes.
* Diagnostic pilots 991 and 992 exposed the warmup reader probing EOF.
  The parser now distinguishes warmup from the final two passes and
  requires positive reads and complete coverage in those passes. Pilot
  993 passed. No syscall-traced execution supplies timings.

| File or projection | SHA-256 |
|---|---|
| `jit/manifest.json` | `4289156b90dfad09a0e144ec3d1108f93198729cac8180e44b0c76c3eda37ed6` |
| `jit/raw.jsonl.gz` | `5d370b1f1abfe01f3ee102c68781cfe85c8092ae20b4453cbf583c257e07523d` |
| `aot/manifest.json` | `593221c8ea9f17965d66432cfd3dea076f613f17e0cea88228bf9202ea15be53` |
| `aot/raw.jsonl.gz` | `0df26ea6ddc6f8367350fc5ff7d114f86e10dca1e1c68f336cc00bbfb624a7a6` |
| `verification.json` | `ab8071eee61a770a5cc8a62bddfcbe567a3cd12f220563452230f72ef4b53fba` |
| `dense.json` | `b6538a61d01c9ef8f428b36187dce508f1f33b199c291e1e60caf6552dfc74b8` |
| Common projection | `69460bb392274b213b9a790ba1d97a52b5ef9f1eca5fdab94e692f2d54e0a764` |

The [projection](data/REPO-PACK-001-20261230-001/common.json) covers the common, deterministic
parts of the two runs. The [reproduction guide](data/REPO-PACK-001-20261230-001/README.md)
specifies the exact summary commands. The trace and per-cut ledger have
separate fingerprints. They do not enter the timing distributions.

## Limitations and decision

**DEFER architectural freeze and production defaults.** The candidate
met the strict byte, resource-accounting and identity checks on the
recorded Linux x64 campaigns. The wider platform and storage evidence
is incomplete. The dense regression also needs an explicit performance
decision. The record is EVIDENCE_READY under the research schema. The
owner-facing status remains **CANDIDATE — PENDING VALIDATION**.

* Require hosted CI, Heavy Validation and CodeQL against the reviewed
  revision. Run [the probe](../../../.github/workflows/repository-native-aot.yml)
  and all six [long-run lanes](../../../.github/workflows/repository-pack-v1.yml)
  on real Windows x64, Linux ARM64 and Linux x64 under JIT and NativeAOT.
  Check ARM CRC, Windows no-replace behavior, non-page-aligned views and
  cross-platform logical maps. Exact physical agreement requires the
  same ID and supplied encodings.
* Repeat on representative local NVMe and owner workloads. A page-cache
  check cannot certify storage latency. Atomic visibility and process
  loss do not qualify power-loss behavior, membership or catalog durability.
  R1-C remains Authority NONE / ACK UNKNOWN / Production DEFER.
* For #145, retain the suite and full 32-byte key. Compare direct
  locations against PackOrdinal plus FrameOrdinal with equal pack-table,
  inverse-map, cold-open and rebuild budgets. Include misses, grouped
  reads and sparse alternative locations. Validate the entire physical
  multiset and reject inconsistent logical lengths. For #145 E3, variant B
  has a 40-byte key-plus-two-UInt32 row in a suite partition before auxiliary
  structures. Variant C cannot read the remaining fields at the payload
  offset. There is no inline header and an empty Raw object allows shared
  offsets. It would need a verified index and disambiguation by ordinal
  or key. Compare A and B on equivalent complete results under BatchLocate,
  fragmented restores and remote index misses. Local lookup results
  cannot establish a primary location or authorize new replicas. Keep
  REPO-INDEX-003 open and StrictDedupA unchanged for #146.
* Do not infer a production pack target, compression, acceleration or
  parallel verification policy. There is no new trust cache (#139), GC
  (#147), network implementation (#148) or delta encoding (#151).
  Sampled interoperability cannot prove all codec behavior. Keep the
  independent frame and CSP gates on backend changes.

## References

* [#144](https://github.com/definitely-stable/ChunkShift/issues/144),
  [#138](https://github.com/definitely-stable/ChunkShift/issues/138),
  [#145](https://github.com/definitely-stable/ChunkShift/issues/145) and
  [#146](https://github.com/definitely-stable/ChunkShift/issues/146).
* [Pack v1 candidate and exact P0 delta](../../architecture/PACK-V1-CANDIDATE.md#6-example-and-compatibility),
  [pre-freeze record](REPO-PACK-001-PREFREEZE-EVIDENCE-20261227-001.md),
  [preregistered protocol](../REPO-PACK-001-FIXED24-PROTOCOL.md)
  and [independent verifier](../../../tools/repository-pack-lab/PACK-V1.md).
* [Compression decision](REPO-COMP-138-DECISION-20261227-001.md),
  [A2.4d](REPO-COMP-001-A2-4D-EVIDENCE-20261227-001.md),
  [locality](REPO-LOC-001-EVIDENCE-20261227-001.md) and
  [R1-C](../../architecture/REPOSITORY-R1C-CLOSEOUT-SYNTHESIS-20261227.md).
  The previous evidence and its exclusions remain historical.
