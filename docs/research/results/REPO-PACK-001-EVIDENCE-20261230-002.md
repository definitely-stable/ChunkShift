# REPO-PACK-001 · Fixed24 and Repository Pack v1

| Field | Record |
|---|---|
| EvidenceId | `REPO-PACK-001/EVIDENCE-20261230-002` |
| Status | EVIDENCE_READY |
| Decision | DEFER architectural freeze and production defaults |
| Owning issues | #144 and #145, with compression input for #138 |
| Implementation | Local branch `feat/144-pack-v1-fixed24`, Refs #144. No PR or remote action |
| Date | 2026-12-30 |

**CANDIDATE — PENDING VALIDATION.** The owner selected Fixed24. This
record tests the implementation and quantifies the trade-offs. The remaining
platform, storage and approval gates are listed below.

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

Both runs use clean `0693cb227d2c444aad64a989fc755f7a1696b183`.
See [exact commands](data/REPO-PACK-001-20261230-002/README.md),
[lab definitions](../../../tools/repository-pack-v1-bench/README.md)
and [verification data](data/REPO-PACK-001-20261230-002/verification.json).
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
| JIT | `RUN-20261230-005-0693cb2-linux-x64` | 11:32:22–13:27:29 | 115.1 | [manifest](data/REPO-PACK-001-20261230-002/jit/manifest.json) · [raw](data/REPO-PACK-001-20261230-002/jit/raw.jsonl.gz) |
| AOT | `RUN-20261230-006-0693cb2-linux-x64` | 13:27:32–15:18:25 | 110.9 | [manifest](data/REPO-PACK-001-20261230-002/aot/manifest.json) · [raw](data/REPO-PACK-001-20261230-002/aot/raw.jsonl.gz) |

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
| Seconds of cgroup throttling across the run | 10.39 | 8.07 |
| Throttled scheduling periods, % | 0.28 | 0.23 |
| Micro cells with a minimum below the 40 ms calibration target, of 232 | 112 | 96 |
| Micro cells with a median below target | 1 | 1 |
| Shortest measured micro batch, ms | 8.51 | 12.19 |
| Warm open/tail cells hitting the prespecified cap at least once, of 136 | 25 | 25 |

All 1,392 measured micro batches per engine were retained. Of those,
139 JIT and 119 NativeAOT batches were shorter than 40 ms. Of the 408
timed candidate batches per engine for each warm I/O operation, 68
and 60 suffix batches and 59 and 71 open batches ran below 20 ms.
The cap was reached in 15 and 20 suffix batches and 50 and 52 open
batches. Only 11 JIT and 18 NativeAOT opens and no suffix batches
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
| SDK 10.0.204, Release solution | PASS. Restore and build, zero warnings. 4,185 executions across Core net8.0 and net10.0 (877 each), Patching (1,659), CLI (194) and Repository (578). A repeat of the 578 and both standalone lab builds passed |
| Independent fixtures | PASS. FastCDC reference and 48 preset digests, BLAKE3 37, CSM 62, CSP 125 including forward-only apply, 10 differential-evidence tests |
| Additional compatibility | PASS. 14,715 CSM cases, 8,440 CSP cases including forward-only apply and 50,000 zstd frame comparisons. Zero disagreements |
| Local package and consumer checks | PASS. Both dependency contracts intact. Patching evidence identical over the fresh Core package and Core 0.1.0 |
| Pack lab | PASS. 32 Python tests including existing P0, 44 reproducible images (11 valid) and 21 external examples (7 valid). All given full-verification verdicts matched |
| Independent interoperability | PASS. Exact writer matches for 10 + 6 supplied-payload images. Each set has one accepted, reader-only optional-hint case. Independent export of six C# images recovered 136,196 bytes each, with all 30 locations for 10 suite-qualified keys rebuilt from the files alone |
| zstd | PASS. 232 generated images (227 exact writer matches and 5 reader-only hints), 315 multiblock and 455 single-segment profiles, 36 FSE cases (18 accepted and reproduced, 18 rejected), four distance cases and four nonzero reserved-mode cases. Same identity and extent checks in both directions |
| Seed 144 | PASS. 10,000 wide-integer geometry and rotation cases. Short campaign 6,123 total including 500 generated, prefixes and trailers (115 accept, 6,008 reject). Separate long campaign 65,536 generated plus 44 fixtures (11,331 accept, 54,249 reject). No C#/Python mismatch |
| NativeAOT Linux x64 | PASS. Serviced SDK 10.0.405, .NET 10.0.16, GCC 14.2.0 and PowerShell 7.6.1. Trimmed self-contained executable ran with dynamic code off. Both engines matched 12 exact cases, eight existing and four mixed, with eight rejection checks in each new lane |
| CPU fallback | PASS. Portable and SSE4.2 paths agreed. With hardware intrinsics disabled, 92 Pack tests passed and the JIT probe reported portable CRC even on opt-in lanes with byte-identical normalized results |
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
  succeed. A bounded metadata check now verifies sequence tables and distances
  regardless of output size. Payload decoding remains with the codec.
  The boundary follows the [Zstandard clarification](https://github.com/facebook/zstd/commit/2758952e767889fe04600b7e9a3daf157f41cf7a)
  allowing exact equality. Distances 1,024 and 1,152 at their respective
  limits pass. Each next value fails. Both installed codecs already
  rejected the four nonzero mode-bit cases. The candidate explicitly
  requires both reserved bits clear for every nonempty sequence section.
* Final review of [the first record](REPO-PACK-001-EVIDENCE-20261230-001.md)
  found a missed validity rule. At `7c64e7d` both readers accepted the
  same seven invalid images among the 36 added cases. Six described only
  one nonzero probability in a sequence FSE distribution. One allowed an
  unused weight 12 in the Huffman alphabet. To reproduce, feed
  [the new cases](../../../tools/repository-pack-lab/v1_matrix.py#L153-L220)
  to both previous readers. See `historicalRegression` in the verification
  data for the exact labels and corpus fingerprint. The fix at `cae77bf`
  checks every sequence section, including frames that fit their window.
  The Huffman check also bounds the FSE alphabet, precision and two
  initial states. The codec still owns literal decoding. Results agree
  with the expected verdicts on all 36. No existing vector changed.
  The reproduction commands at `0693cb2` also retain both logs required
  by the NativeAOT verifier. Earlier instructions omitted those files.
* Linux x64 NativeAOT restore under SDK 10.0.204 failed package audit
  (NU1903 on the bundled ILCompiler versions). The serviced SDK is allowed
  by the existing `latestFeature` policy. Warnings as errors, trimming and
  AOT checks stay enabled. No provider, package baseline or public API
  change was used to bypass a gate.

## Acceptance audit for #144

These references use [candidate sections](../../architecture/PACK-V1-CANDIDATE.md) and line numbers at `0693cb2` in the
[implementation](../../../src/ChunkShift.Repository/Packs/) and
[test](../../../tests/ChunkShift.Repository.Tests/Packs/) roots, omitting
`.cs`. The first column follows the issue's checklist in order.
[Verification data](data/REPO-PACK-001-20261230-002/verification.json)
includes exact corpus fingerprints and the process-case ledger.
PASS means the stated scope on this Linux x64 host.

| #144 | Implementation | Test | Evidence | Status |
|---|---|---|---|---|
| 1. Independent PackId and PackDigest | §1, [PackWire 10](../../../src/ChunkShift.Repository/Packs/PackWire.cs#L10), [PackVerification 33](../../../src/ChunkShift.Repository/Packs/PackVerification.cs#L33) | [PackVectorTests 91](../../../tests/ChunkShift.Repository.Tests/Packs/PackVectorTests.cs#L91), [PackRecoveryTests 13](../../../tests/ChunkShift.Repository.Tests/Packs/PackRecoveryTests.cs#L13) | All trusted descriptor fields and live source checked, new digest after copy | PASS |
| 2. One suite | §§1–2, [PackIngest 111](../../../src/ChunkShift.Repository/Packs/PackIngest.cs#L111), [PackReader 173](../../../src/ChunkShift.Repository/Packs/PackReader.cs#L173) | [PackIngestTests 58](../../../tests/ChunkShift.Repository.Tests/Packs/PackIngestTests.cs#L58), [132](../../../tests/ChunkShift.Repository.Tests/Packs/PackIngestTests.cs#L132) | Suite rotation, two namespaces, real CDC and duplicate handling | PASS |
| 3. Versioned format | §2, [PackWire 10–63](../../../src/ChunkShift.Repository/Packs/PackWire.cs#L10-L63), [PackReader 94](../../../src/ChunkShift.Repository/Packs/PackReader.cs#L94) | [PackVectorTests 13](../../../tests/ChunkShift.Repository.Tests/Packs/PackVectorTests.cs#L13), [68](../../../tests/ChunkShift.Repository.Tests/Packs/PackVectorTests.cs#L68) | 44 vectors, external examples, feature and P0 rejection checks | PASS |
| 4. Bounded suffix | §4, [PackReader 68](../../../src/ChunkShift.Repository/Packs/PackReader.cs#L68), [94](../../../src/ChunkShift.Repository/Packs/PackReader.cs#L94) | [PackRangeTests 10](../../../tests/ChunkShift.Repository.Tests/Packs/PackRangeTests.cs#L10), [40](../../../tests/ChunkShift.Repository.Tests/Packs/PackRangeTests.cs#L40), [152](../../../tests/ChunkShift.Repository.Tests/Packs/PackRangeTests.cs#L152) | One 104-byte interval, independent of short reads. No payload at open | PASS |
| 5. Independent frames | §3, [PackDecoder 45](../../../src/ChunkShift.Repository/Packs/PackDecoder.cs#L45), [ZstdWindowGuard 38](../../../src/ChunkShift.Repository/Packs/ZstdWindowGuard.cs#L38) | [PackCodecTests 49](../../../tests/ChunkShift.Repository.Tests/Packs/PackCodecTests.cs#L49), [79](../../../tests/ChunkShift.Repository.Tests/Packs/PackCodecTests.cs#L79), [146–208](../../../tests/ChunkShift.Repository.Tests/Packs/PackCodecTests.cs#L146-L208), [216–284](../../../tests/ChunkShift.Repository.Tests/Packs/PackCodecTests.cs#L216-L284), Python oracle tests | 232 codec images, window and sequence boundaries, 315 multiblock and 455 single-segment profiles, 36 FSE cases, dictionary refusal | PASS |
| 6. Independent orderings | §2.2, [PackWriter 176](../../../src/ChunkShift.Repository/Packs/PackWriter.cs#L176), [PackIndex 33](../../../src/ChunkShift.Repository/Packs/PackIndex.cs#L33), [95](../../../src/ChunkShift.Repository/Packs/PackIndex.cs#L95), [112](../../../src/ChunkShift.Repository/Packs/PackIndex.cs#L112) | [PackRawTests 61](../../../tests/ChunkShift.Repository.Tests/Packs/PackRawTests.cs#L61), [PackVectorTests 13](../../../tests/ChunkShift.Repository.Tests/Packs/PackVectorTests.cs#L13) | Full maps including ordinals and permutations, sparse read beyond 4 GiB | PASS |
| 7. Physical checksum | §2.3, [PackIndex 163](../../../src/ChunkShift.Repository/Packs/PackIndex.cs#L163), shared CRC32C | [PackVectorTests 13](../../../tests/ChunkShift.Repository.Tests/Packs/PackVectorTests.cs#L13), probe, micro | Exact byte equivalence and portable/SSE4.2 timings. Keep CRC32C over every stored frame | PASS here, ARM64 NOT RUN |
| 8. Rebuild | §4, [PackRebuilder 30](../../../src/ChunkShift.Repository/Packs/PackRebuilder.cs#L30) | [PackIngestTests 14](../../../tests/ChunkShift.Repository.Tests/Packs/PackIngestTests.cs#L14), [PackRecoveryTests 92](../../../tests/ChunkShift.Repository.Tests/Packs/PackRecoveryTests.cs#L92), [166](../../../tests/ChunkShift.Repository.Tests/Packs/PackRecoveryTests.cs#L166) | Deleted derived indexes, permutations, orphans, alternatives, repeated ID refusal and independent map of 30 locations | PASS |
| 9. Malformed input and limits | §§3–4, [PackLayout 131](../../../src/ChunkShift.Repository/Packs/PackLayout.cs#L131), [PackReader 94](../../../src/ChunkShift.Repository/Packs/PackReader.cs#L94), [PackIndex 33](../../../src/ChunkShift.Repository/Packs/PackIndex.cs#L33) | [PackLayoutTests 13–73](../../../tests/ChunkShift.Repository.Tests/Packs/PackLayoutTests.cs#L13-L73), [PackRangeTests 40–167](../../../tests/ChunkShift.Repository.Tests/Packs/PackRangeTests.cs#L40-L167), v1_differential.py | Wide-integer and sparse checks, all cuts, resealed mutations, exact verdicts and maps | PASS on recorded campaigns |
| 10. Bounded writer | §§5, 7.1, [PackWriter 100](../../../src/ChunkShift.Repository/Packs/PackWriter.cs#L100), [176](../../../src/ChunkShift.Repository/Packs/PackWriter.cs#L176), [PackIngest 111](../../../src/ChunkShift.Repository/Packs/PackIngest.cs#L111), [173](../../../src/ChunkShift.Repository/Packs/PackIngest.cs#L173) | [PackBudgetTests 11–160](../../../tests/ChunkShift.Repository.Tests/Packs/PackBudgetTests.cs#L11-L160), [PackCodecTests 125](../../../tests/ChunkShift.Repository.Tests/Packs/PackCodecTests.cs#L125), [286–300](../../../tests/ChunkShift.Repository.Tests/Packs/PackCodecTests.cs#L286-L300) | Exact admission, rollback and dense rotation at 65,537. See resource measurements | PASS |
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
| JIT | 20 | 15.07 | 16.36 | 1.05 [0.67–3.59] | 1.29 [0.37–3.38] | 0.92 [0.59–1.30] | 0.89 [0.49–2.71] |
| JIT | 177 | 16.21 | 15.43 | 0.86 [0.64–3.28] | 1.07 [0.58–2.18] | 1.05 [0.98–1.23] | 1.25 [0.92–1.84] |
| JIT | 256 | 16.64 | 15.45 | 0.96 [0.57–1.66] | 0.97 [0.57–1.43] | 0.77 [0.46–1.47] | 1.03 [0.65–1.49] |
| JIT | 512 | 16.56 | 17.52 | 1.06 [0.59–1.40] | 1.04 [0.84–1.23] | 1.31 [1.07–3.07] | 1.25 [0.80–1.74] |
| JIT | 1,024 | 15.64 | 15.07 | 0.97 [0.59–1.15] | 0.84 [0.57–1.02] | 0.70 [0.36–1.56] | 0.80 [0.25–1.47] |
| JIT | 4,096 | 22.77 | 21.10 | 1.10 [0.75–2.01] | 1.13 [0.63–2.01] | 0.82 [0.52–1.71] | 0.90 [0.63–1.42] |
| JIT | 16,384 | 18.00 | 20.69 | 0.96 [0.49–1.84] | 1.09 [0.52–2.54] | 1.00 [0.48–1.45] | 0.75 [0.45–1.35] |
| JIT | 65,536 | 17.32 | 14.65 | 0.92 [0.59–1.33] | 0.81 [0.78–1.31] | 1.01 [0.48–1.35] | 0.97 [0.27–5.51] |
| AOT | 20 | 16.54 | 14.99 | 0.99 [0.62–2.96] | 1.14 [0.79–1.34] | 0.71 [0.53–1.08] | 0.95 [0.46–1.59] |
| AOT | 177 | 12.78 | 14.05 | 1.09 [0.91–1.99] | 1.01 [0.55–1.54] | 0.86 [0.64–1.09] | 1.13 [0.54–2.07] |
| AOT | 256 | 17.16 | 14.36 | 1.21 [0.59–1.55] | 1.04 [0.88–1.20] | 1.00 [0.80–2.38] | 1.02 [0.53–3.04] |
| AOT | 512 | 16.36 | 13.22 | 0.93 [0.67–1.27] | 1.08 [0.83–1.44] | 1.07 [0.70–1.83] | 0.84 [0.49–1.70] |
| AOT | 1,024 | 16.84 | 12.81 | 1.09 [0.55–1.34] | 1.14 [0.64–1.27] | 1.09 [0.93–1.39] | 0.98 [0.80–1.95] |
| AOT | 4,096 | 12.79 | 14.49 | 1.16 [0.86–2.99] | 0.92 [0.51–2.18] | 1.05 [0.46–1.35] | 1.02 [0.74–1.61] |
| AOT | 16,384 | 16.38 | 15.80 | 0.94 [0.60–1.33] | 1.00 [0.78–1.24] | 1.05 [0.64–1.66] | 0.95 [0.54–1.13] |
| AOT | 65,536 | 11.63 | 12.32 | 1.02 [0.41–1.29] | 0.82 [0.38–1.55] | 1.05 [0.59–1.88] | 1.07 [0.72–1.30] |

### Full-key lookup alternatives for #145

Fixed24 is in ns/lookup. The other columns divide times by the matched
Fixed24 control. All use 4,096 probes with 25% misses. With the reverse map
needed by the operation, direct and split-direct controls use 64N bytes,
two-level controls 60N and materialized frames 68N. When scanning in
physical order with all keys, charge a further 4N to the two-level and
materialized variants. These are local layouts under a known pack handle.

| Mode | N | Fixed24, ns | Direct / F24 | SoA two-level / F24 | SoA Direct / F24 | Materialized / F24 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| JIT | 177 | 91.36 | 1.17 [0.78–1.83] | 1.08 [0.80–1.60] | 0.91 [0.64–1.18] | 0.95 [0.49–1.60] |
| JIT | 512 | 111.97 | 0.94 [0.58–1.23] | 0.78 [0.51–1.20] | 0.88 [0.69–1.35] | 0.91 [0.52–1.27] |
| JIT | 65,536 | 292.32 | 1.37 [0.35–1.78] | 1.75 [0.22–3.49] | 3.88 [0.46–8.68] | 1.23 [0.24–4.09] |
| AOT | 177 | 85.01 | 0.80 [0.42–1.66] | 0.89 [0.37–1.47] | 0.82 [0.35–1.86] | 0.85 [0.52–1.20] |
| AOT | 512 | 89.50 | 0.99 [0.76–4.37] | 1.43 [0.83–2.44] | 1.11 [0.77–1.94] | 1.12 [0.77–1.85] |
| AOT | 65,536 | 301.92 | 1.09 [0.62–1.79] | 1.05 [0.57–1.43] | 1.22 [0.61–1.86] | 1.80 [0.73–2.09] |

### Physical CRC decision

One in-memory checksum over the indicated domain. Metadata rows use
N = 177 and 65,536. The last 104 bytes include 96 CRC-covered bytes.

| Mode | CRC32C | bytes | Portable, µs | SSE4.2, µs | SSE4.2 / portable |
| --- | ---: | ---: | ---: | ---: | ---: |
| JIT | tail | 96 | 0.320 | 0.014 | 0.045 [0.027–0.126] |
| JIT | metadata | 10,684 | 37.422 | 2.115 | 0.057 [0.039–0.089] |
| JIT | metadata | 3,932,224 | 13,901.770 | 609.484 | 0.045 [0.040–0.054] |
| JIT | frame | 16,384 | 49.216 | 3.470 | 0.062 [0.020–0.081] |
| JIT | frame | 65,536 | 271.782 | 16.260 | 0.058 [0.047–0.075] |
| JIT | frame | 262,144 | 1,003.075 | 49.106 | 0.056 [0.034–0.089] |
| AOT | tail | 96 | 0.395 | 0.019 | 0.041 [0.015–0.066] |
| AOT | metadata | 10,684 | 39.201 | 1.907 | 0.053 [0.035–0.060] |
| AOT | metadata | 3,932,224 | 14,013.121 | 609.605 | 0.050 [0.027–0.056] |
| AOT | frame | 16,384 | 61.726 | 2.957 | 0.042 [0.031–0.111] |
| AOT | frame | 65,536 | 280.861 | 14.584 | 0.042 [0.035–0.149] |
| AOT | frame | 262,144 | 1,033.496 | 41.419 | 0.043 [0.035–0.070] |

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
| JIT | BLAKE3 | p0 | 0.049 | 17.5 | 0.036 | 631.2 | 3,557.6 | 0.102 | 0.110 | 0.098 |
| JIT | BLAKE3 | raw | 0.062 | 27.8 | 0.033 | 453.7 | 2,609.8 | 0.089 | 0.104 | 0.113 |
| JIT | BLAKE3 | z3 | 0.045 | 31.7 | 0.026 | 447.2 | 2,384.4 | 0.110 | 0.060 | 0.067 |
| JIT | BLAKE3 | rawh | 0.092 | 25.1 | 0.049 | 89.1 | 1,181.1 | 0.208 | 0.304 | 0.305 |
| JIT | BLAKE3 | z3h | 0.045 | 31.2 | 0.034 | 294.0 | 2,413.3 | 0.108 | 0.081 | 0.087 |
| JIT | SHA-256 | p0 | 0.045 | 17.3 | 0.035 | 561.7 | 3,020.0 | 0.092 | 0.104 | 0.099 |
| JIT | SHA-256 | raw | 0.055 | 19.8 | 0.026 | 644.3 | 3,720.6 | 0.087 | 0.093 | 0.090 |
| JIT | SHA-256 | z3 | 0.026 | 42.2 | 0.020 | 648.6 | 3,645.0 | 0.086 | 0.058 | 0.056 |
| JIT | SHA-256 | rawh | 0.086 | 19.2 | 0.036 | 142.9 | 1,407.4 | 0.177 | 0.173 | 0.226 |
| JIT | SHA-256 | z3h | 0.046 | 25.6 | 0.030 | 335.4 | 2,384.1 | 0.113 | 0.074 | 0.089 |
| AOT | BLAKE3 | p0 | 0.034 | 11.4 | 0.038 | 683.1 | 4,001.1 | 0.098 | 0.090 | 0.080 |
| AOT | BLAKE3 | raw | 0.035 | 7.7 | 0.024 | 656.8 | 3,798.4 | 0.071 | 0.088 | 0.082 |
| AOT | BLAKE3 | z3 | 0.035 | 8.6 | 0.022 | 700.7 | 3,454.4 | 0.082 | 0.050 | 0.048 |
| AOT | BLAKE3 | rawh | 0.078 | 6.9 | 0.032 | 236.2 | 2,258.1 | 0.149 | 0.279 | 0.267 |
| AOT | BLAKE3 | z3h | 0.036 | 6.2 | 0.027 | 364.0 | 2,639.6 | 0.101 | 0.070 | 0.082 |
| AOT | SHA-256 | p0 | 0.047 | 5.7 | 0.026 | 687.3 | 3,641.3 | 0.085 | 0.073 | 0.085 |
| AOT | SHA-256 | raw | 0.046 | 6.5 | 0.025 | 530.8 | 3,961.0 | 0.070 | 0.096 | 0.090 |
| AOT | SHA-256 | z3 | 0.042 | 4.6 | 0.022 | 491.7 | 2,250.0 | 0.088 | 0.054 | 0.048 |
| AOT | SHA-256 | rawh | 0.047 | 4.3 | 0.035 | 209.5 | 2,835.3 | 0.165 | 0.248 | 0.138 |
| AOT | SHA-256 | z3h | 0.033 | 5.5 | 0.025 | 461.0 | 3,722.3 | 0.095 | 0.077 | 0.072 |

Paired elapsed times for the same mixed stream.

| Mode | Suite | Pair | Write | Ingest | p95 | Verify | Rebuild |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| JIT | BLAKE3 | raw/p0 | 0.76 [0.64–1.36] | 1.15 [0.89–1.37] | 0.69 [0.33–0.93] | 0.96 [0.41–1.47] | 0.88 [0.78–0.93] |
| JIT | BLAKE3 | z3/raw | 1.37 [0.64–2.13] | 1.32 [0.99–1.59] | 0.99 [0.82–1.78] | 0.76 [0.59–0.94] | 0.80 [0.71–1.02] |
| JIT | BLAKE3 | rawh/raw | 0.74 [0.48–0.96] | 0.71 [0.45–0.80] | 0.48 [0.37–1.00] | 0.37 [0.21–0.62] | 0.37 [0.24–0.71] |
| JIT | BLAKE3 | z3h/rawh | 1.89 [1.15–4.68] | 1.48 [1.10–2.50] | 2.18 [0.47–8.31] | 1.75 [0.93–2.56] | 1.87 [0.87–2.34] |
| JIT | SHA-256 | raw/p0 | 0.79 [0.75–1.20] | 1.34 [0.71–2.06] | 1.23 [0.62–3.79] | 1.02 [0.54–1.88] | 0.97 [0.51–2.48] |
| JIT | SHA-256 | z3/raw | 1.89 [1.41–2.84] | 1.13 [0.71–1.88] | 0.83 [0.69–2.61] | 0.87 [0.48–1.59] | 0.71 [0.55–1.22] |
| JIT | SHA-256 | rawh/raw | 0.64 [0.50–0.77] | 0.69 [0.37–1.06] | 0.42 [0.13–1.01] | 0.55 [0.37–0.88] | 0.32 [0.24–1.04] |
| JIT | SHA-256 | z3h/rawh | 1.82 [1.24–2.38] | 1.23 [0.93–2.12] | 1.90 [0.97–2.54] | 1.14 [0.60–1.65] | 1.01 [0.62–2.50] |
| AOT | BLAKE3 | raw/p0 | 0.95 [0.41–1.15] | 1.49 [1.01–1.88] | 1.08 [0.71–1.88] | 0.80 [0.60–1.73] | 0.90 [0.68–1.44] |
| AOT | BLAKE3 | z3/raw | 1.09 [0.68–2.14] | 1.04 [0.77–1.54] | 0.96 [0.40–1.32] | 0.94 [0.37–1.75] | 0.92 [0.36–1.10] |
| AOT | BLAKE3 | rawh/raw | 0.51 [0.35–0.71] | 0.63 [0.58–1.05] | 0.65 [0.16–1.08] | 0.31 [0.16–0.97] | 0.31 [0.21–0.51] |
| AOT | BLAKE3 | z3h/rawh | 2.18 [1.59–2.64] | 1.35 [0.65–3.18] | 1.28 [0.70–2.33] | 1.78 [1.43–2.63] | 1.69 [1.02–2.28] |
| AOT | SHA-256 | raw/p0 | 0.91 [0.59–1.63] | 1.23 [0.80–1.42] | 1.29 [0.34–1.54] | 0.82 [0.55–1.44] | 0.92 [0.52–1.66] |
| AOT | SHA-256 | z3/raw | 1.37 [0.83–1.67] | 1.21 [0.77–1.72] | 0.74 [0.49–1.71] | 0.86 [0.60–1.01] | 0.99 [0.71–1.08] |
| AOT | SHA-256 | rawh/raw | 0.81 [0.56–1.87] | 0.71 [0.34–1.07] | 0.61 [0.33–1.56] | 0.45 [0.24–1.01] | 0.55 [0.38–0.95] |
| AOT | SHA-256 | z3h/rawh | 1.45 [0.75–2.48] | 1.63 [0.82–1.96] | 1.27 [1.02–2.39] | 1.37 [0.66–2.36] | 1.34 [0.66–1.98] |

### Open, direct access and mapped views

Mixed, BLAKE3, 32 MiB. First set is first access to the full pack set by
the application. Warm suffix, structural open (including suffix), allocated
bytes at open, ordinal and full-key lookups are means per operation within
a calibrated batch. The last two columns compare mmap against positional
FileStream access on the same files. The cache treatment is per file.
A page-cold start says nothing about the device cache.

| Mode | Lane | First set, ms | Tail, µs | Open, µs | Open alloc, B | Ordinal, ns | Lookup, ns | mmap / file p95 | mmap / file open |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| JIT | raw | 20.57 | 14.92 | 348.18 | 18,697 | 69.66 | 100.10 | 1.20 [0.81–1.76] | 0.46 [0.21–1.40] |
| JIT | z3 | 12.96 | 6.82 | 514.80 | 40,131 | 56.65 | 126.74 | 1.05 [0.48–1.90] | 0.38 [0.17–0.82] |
| JIT | rawh | 15.27 | 9.41 | 57.20 | 18,721 | 54.52 | 142.14 | 0.85 [0.30–3.02] | 0.24 [0.03–6.68] |
| JIT | z3h | 5.59 | 14.12 | 119.78 | 40,151 | 79.93 | 135.21 | 0.84 [0.29–1.78] | 0.27 [0.16–0.84] |
| AOT | raw | 17.16 | 17.50 | 374.47 | 18,733 | 104.58 | 181.43 | 0.95 [0.54–2.29] | 1.05 [0.09–3.76] |
| AOT | z3 | 11.30 | 11.98 | 392.75 | 40,138 | 73.83 | 155.69 | 1.00 [0.65–1.57] | 0.42 [0.07–1.26] |
| AOT | rawh | 12.15 | 13.13 | 66.72 | 18,727 | 89.53 | 134.77 | 0.76 [0.45–1.23] | 0.17 [0.01–0.42] |
| AOT | z3h | 8.84 | 11.93 | 294.17 | 40,150 | 89.18 | 202.37 | 0.90 [0.58–1.72] | 0.08 [0.04–0.75] |

### Encoded transfer versus decode and re-encode

Mixed at 32 MiB. Source, transfer and destination verification times
refer to the copy lane. GiB/s uses stored bytes over transfer-only time.
The two ratios compare the transfer step and then all three phases against
their re-encoding counterparts. Each total was formed before aggregation.

| Mode | Suite | Lane | Source, ms | Copy, ms | Verify, ms | Copy, GiB/s | Recode, GiB/s | Write ratio | Total ratio |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| JIT | BLAKE3 | raw | 2,651.1 | 5,667.1 | 2,310.0 | 0.045 | 0.042 | 0.96 [0.78–1.34] | 1.03 [0.87–1.36] |
| JIT | BLAKE3 | z3 | 2,173.9 | 2,696.6 | 1,796.3 | 0.045 | 0.014 | 0.28 [0.25–0.63] | 0.47 [0.39–0.83] |
| JIT | BLAKE3 | rawh | 1,141.7 | 2,008.1 | 837.3 | 0.125 | 0.114 | 0.93 [0.55–1.38] | 1.05 [0.65–1.37] |
| JIT | BLAKE3 | z3h | 1,952.5 | 1,889.0 | 1,445.4 | 0.064 | 0.014 | 0.24 [0.10–0.35] | 0.49 [0.26–0.82] |
| JIT | SHA-256 | raw | 3,845.2 | 6,891.8 | 2,576.5 | 0.036 | 0.033 | 0.85 [0.73–1.03] | 0.99 [0.78–1.13] |
| JIT | SHA-256 | z3 | 2,019.0 | 2,473.3 | 1,960.4 | 0.049 | 0.014 | 0.25 [0.22–0.39] | 0.45 [0.38–0.58] |
| JIT | SHA-256 | rawh | 1,466.1 | 1,953.5 | 948.7 | 0.129 | 0.083 | 0.71 [0.39–0.94] | 0.84 [0.51–1.19] |
| JIT | SHA-256 | z3h | 1,515.1 | 1,165.8 | 1,280.9 | 0.104 | 0.020 | 0.18 [0.14–0.27] | 0.44 [0.40–0.59] |
| AOT | BLAKE3 | raw | 3,841.5 | 7,569.6 | 3,166.0 | 0.033 | 0.031 | 0.83 [0.76–1.25] | 0.97 [0.91–1.24] |
| AOT | BLAKE3 | z3 | 2,718.5 | 3,411.1 | 2,259.6 | 0.036 | 0.013 | 0.35 [0.26–0.56] | 0.60 [0.47–0.88] |
| AOT | BLAKE3 | rawh | 1,735.3 | 2,643.5 | 1,185.8 | 0.095 | 0.069 | 0.91 [0.44–1.14] | 1.04 [0.63–1.19] |
| AOT | BLAKE3 | z3h | 1,670.7 | 1,317.1 | 1,567.9 | 0.094 | 0.019 | 0.18 [0.16–0.27] | 0.46 [0.36–0.57] |
| AOT | SHA-256 | raw | 2,870.9 | 5,486.3 | 2,654.0 | 0.046 | 0.040 | 0.96 [0.53–1.04] | 1.00 [0.62–1.12] |
| AOT | SHA-256 | z3 | 2,432.4 | 2,736.0 | 2,525.8 | 0.045 | 0.014 | 0.36 [0.28–0.40] | 0.58 [0.53–0.80] |
| AOT | SHA-256 | rawh | 1,622.1 | 2,226.1 | 1,049.5 | 0.112 | 0.100 | 0.83 [0.60–1.71] | 0.99 [0.81–1.83] |
| AOT | SHA-256 | z3h | 1,569.8 | 1,278.1 | 1,341.2 | 0.098 | 0.015 | 0.19 [0.09–0.44] | 0.44 [0.26–0.86] |

### Stress and dense rebuild

BLAKE3 at 32 MiB, portable CRC32C. Incompressible and very small
objects can incur compression attempts without any compressed output.

| Mode | Case | Raw, bytes | L3, bytes | Zstd frames | Raw p95, µs | L3 p95, µs | L3 / Raw Write | L3 / Raw p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| JIT | low-entropy | 16,781,344 | 34,028 | 66 | 5,482.30 | 2,274.51 | 0.31 [0.17–0.68] | 0.48 [0.33–0.77] |
| JIT | incompressible | 16,790,464 | 16,790,464 | 0 | 1,803.88 | 1,335.60 | 0.91 [0.61–1.48] | 0.72 [0.48–1.06] |
| JIT | tiny-final | 3,962,034 | 8,002 | 16 | 4,271.59 | 2,340.30 | 0.61 [0.07–1.44] | 0.61 [0.25–0.77] |
| JIT | dense | 4,456,852 | 4,456,852 | 0 | 23.77 | 8.05 | 1.18 [0.31–2.80] | 0.65 [0.05–3.90] |
| AOT | low-entropy | 16,781,344 | 34,028 | 66 | 5,607.50 | 2,799.43 | 0.37 [0.08–0.88] | 0.59 [0.16–0.94] |
| AOT | incompressible | 16,790,464 | 16,790,464 | 0 | 1,914.57 | 2,217.96 | 1.16 [0.42–2.02] | 1.01 [0.85–2.08] |
| AOT | tiny-final | 3,962,034 | 8,002 | 16 | 5,047.46 | 3,694.21 | 0.53 [0.26–3.26] | 0.78 [0.33–0.89] |
| AOT | dense | 4,456,852 | 4,456,852 | 0 | 15.19 | 10.32 | 1.97 [0.80–2.92] | 0.81 [0.08–3.07] |

Detailed density case. The first two times are rebuild wall time for
the entire two-pack set. CPU and allocations are process-wide for that
step, including async continuations.

| Mode | Suite | P0, ms | v1, ms | Rebuild v1/P0 | Verify v1/P0 | P0 CPU, ms | v1 CPU, ms | v1 alloc MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| JIT | BLAKE3 | 235.9 | 1,014.6 | 3.80 [2.06–7.41] | 1.60 [0.66–2.54] | 263.0 | 1,706.7 | 68.7 |
| JIT | SHA-256 | 408.1 | 1,223.5 | 4.04 [1.24–8.94] | 1.40 [1.10–2.55] | 435.3 | 2,174.4 | 73.2 |
| AOT | BLAKE3 | 246.7 | 755.7 | 2.90 [1.20–9.45] | 2.25 [1.14–3.64] | 269.6 | 1,062.2 | 68.8 |
| AOT | SHA-256 | 346.5 | 1,140.9 | 3.51 [2.81–4.83] | 1.15 [0.86–1.89] | 366.3 | 1,624.4 | 73.3 |

### Memory accounting

BLAKE3, 32 MiB, MiB throughout. Allocation deltas are all-thread totals.
Working sets are snapshots of the reported **process** peak. The last
column is the largest final observation across six processes. Mapped pages
are included when that control is enabled. Never subtract peak snapshots
to claim the memory cost of one operation. In 74 of 384 JIT path workers
and 62 of 384 NativeAOT workers, the last OS estimate was lower than
an earlier sample (by up to 995,328 and 585,728 bytes respectively).
Across all phases and paths the largest observations were 346,632,192
and 305,700,864 bytes. See `counts.py` for the separate maxima.

| Mode | Case | Lane | Write alloc | Verify alloc | Rebuild alloc | RSS write | RSS before rebuild | RSS rebuild | Max final RSS |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| JIT | mixed | raw | 3.4 | 3.4 | 4.6 | 71.3 | 324.6 | 324.6 | 326.9 |
| JIT | mixed | z3 | 3.6 | 3.2 | 4.5 | 72.0 | 200.5 | 200.5 | 204.5 |
| JIT | dense | p0 | 25.3 | 23.6 | 62.4 | 69.8 | 106.6 | 117.5 | 137.3 |
| JIT | dense | raw | 15.3 | 34.4 | 68.7 | 72.3 | 105.6 | 119.4 | 150.2 |
| AOT | mixed | raw | 3.9 | 3.4 | 4.7 | 36.1 | 287.7 | 287.7 | 289.3 |
| AOT | mixed | z3 | 3.1 | 3.3 | 4.5 | 36.0 | 159.8 | 159.8 | 162.9 |
| AOT | dense | p0 | 25.3 | 23.6 | 62.4 | 34.8 | 70.5 | 79.6 | 101.2 |
| AOT | dense | raw | 15.3 | 34.4 | 68.8 | 36.7 | 69.2 | 100.1 | 112.8 |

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
match their 60N model, including incompressible fallbacks. The new binary set has 22 chunks and 1,393,152 raw bytes
(SHA-256 prefix `b06cb5f10476`). The historical 20-chunk set had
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
| real-dotnet-bins | 22 | 1,393,152 | 550,033 | 551,697 | 551,521 | 551,521 | 60.4466 | 60.4542 | 60.4592 |

Separate paired comparisons at 32 MiB with the **500 bps** policy
and SSE4.2. Holdout is synthetic managed-binary-holdout. The .NET row is
the fresh binary aggregate. At a given suite and corpus the query streams
are identical across lanes.

| Mode | Suite | Case | Raw p95, µs | L3 p95, µs | L3 / Raw p50 | L3 / Raw p95 | L3 / Raw Write |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| JIT | BLAKE3 | Holdout | 755.4 | 1,650.8 | 4.64 [2.77–13.30] | 2.59 [0.56–8.25] | 1.75 [0.33–5.41] |
| JIT | BLAKE3 | .NET | 826.8 | 2,121.9 | 5.34 [2.97–8.12] | 3.27 [1.14–5.50] | 2.17 [0.20–4.14] |
| JIT | SHA-256 | Holdout | 1,094.9 | 2,543.0 | 3.92 [2.25–10.12] | 2.34 [0.84–5.87] | 2.59 [0.79–3.45] |
| JIT | SHA-256 | .NET | 1,563.0 | 2,101.4 | 3.14 [2.50–6.36] | 1.30 [0.83–2.43] | 2.61 [0.48–4.97] |
| AOT | BLAKE3 | Holdout | 777.6 | 1,891.0 | 2.99 [2.66–8.05] | 3.40 [1.50–4.54] | 2.49 [1.50–9.73] |
| AOT | BLAKE3 | .NET | 808.9 | 1,687.0 | 3.62 [3.01–4.72] | 2.05 [1.32–3.83] | 4.89 [2.93–10.77] |
| AOT | SHA-256 | Holdout | 1,601.1 | 3,244.4 | 3.73 [3.18–4.69] | 2.13 [1.57–3.35] | 1.39 [0.38–6.30] |
| AOT | SHA-256 | .NET | 1,649.6 | 2,418.8 | 4.29 [3.33–5.87] | 1.97 [0.71–4.53] | 4.47 [1.82–5.61] |

On the first largest frame of managed-binary-holdout (228,962 raw bytes,
BLAKE3), time the preloaded CRC, raw identity check and complete verification
with fresh versus reused decoder context. The CRC and key columns are
isolated controls and are not additive components of measured request p95.

| Mode | Lane | Stored, B | CRC, µs | ChunkId, µs | Fresh, µs | Reused, µs | Reused / fresh |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| JIT | rawh | 228,962 | 49.47 | 86.37 | 88.63 | 76.52 | 1.00 [0.48–1.09] |
| JIT | z1h | 95,250 | 16.84 | 73.91 | 737.29 | 655.31 | 0.92 [0.70–1.44] |
| JIT | z3h | 94,661 | 18.03 | 79.10 | 731.06 | 957.86 | 1.17 [0.88–2.11] |
| AOT | rawh | 228,962 | 41.44 | 209.58 | 227.57 | 244.05 | 1.15 [0.77–1.91] |
| AOT | z1h | 95,250 | 17.26 | 226.28 | 863.80 | 1,120.57 | 1.27 [0.43–1.70] |
| AOT | z3h | 94,661 | 22.88 | 278.22 | 1,193.73 | 1,068.87 | 0.84 [0.47–1.72] |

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
| Copied frames | 122,796 | 122,796 |
| Copied bytes | 9,908,120,436 | 9,908,120,436 |
| Source codec decodes | 43,848 | 43,848 |
| Transfer codec calls | 0 | 0 |
| Destination codec decodes | 43,848 | 43,848 |

The following paired elapsed-time ratios are JIT then NativeAOT.

* **Width.** 39 of 40 and 40 of 40 width-only ranges include one.
  The byte reduction is exact. The controls do not establish a general
  lookup or decode advantage.
* **Mixed file path.** On BLAKE3 at 32 MiB, accelerated versus portable
  Raw write took 0.74× [0.48–0.96] and 0.51× [0.35–0.71]. The SHA-256 Raw
  candidate/P0 ingest ratios were 1.34× [0.71–2.06] and 1.23× [0.80–1.42].
  They include different flush, readback and installation guarantees.
* **Transfer.** Total copy versus re-encode on the same BLAKE3 input,
  portable CRC and L3 took 0.47× [0.39–0.83] and 0.60× [0.47–0.88]. For
  Raw, preparing the stronger source binding can cost more than the work
  saved. A successful transfer does not remove either verification.
* **Holdout.** With accelerated CRC, the BLAKE3 L3/Raw p95 ratios on the
  synthetic binary holdout were 2.59× [0.56–8.25] and 3.40× [1.50–4.54]. The
  separate tiny-final BLAKE3 v1 Raw/P0 restore ratios were 2.36× [0.80–3.11] and 0.91× [0.59–1.15].

### Scope of the observed performance signals

* **Lookup controls.** Only one of 80 width comparisons excluded one,
  JIT ordinal lookup at 512 records (1.311× [1.066–3.066]). The range
  for direct 60-byte full-key lookup versus Fixed24 at 65,536 was
  1.37× [0.35–1.78] on JIT and 1.09× [0.62–1.79] on NativeAOT.
  The physical metadata scan using that layout took 6.23× [2.11–10.58]
  and 8.27× [1.76–12.37]. Include row order, the reverse map and the
  actual pack-table access pattern when testing #145.
* **Mapped views.** First page-cold open with view setup had a higher
  mmap/file median in 17 of 20 JIT and 19 of 20 NativeAOT cells. The
  range exceeded one in 11 and 12 cells. On warm suffix access 19 of
  20 ranges per engine favored mmap. For warm structural opens the
  counts were 16 and 15. For p95 verified reads only 8 and 3 favored
  mmap, the others included one. Page residency was checked after
  eviction and again after reading each file in full. Retain positional
  reads for this candidate.
* **Compression.** All 16 accelerated L1 or L3 versus Raw p50 ranges
  over both binary sets, suites and engines exceeded one. The historical
  Windows BLAKE3 holdout L3 p95 ratio of 2.22 lies inside both broad
  ranges. These observations cannot establish the Windows effect here.
  In each engine all 12 compressed-lane ranges favored the copy step
  alone. Including source preparation and destination verification
  leaves 10 of 12 on JIT and 11 of 12 on NativeAOT. Profile decode on
  the target host before adopting defaults.

### Additional paired diagnostics

These additional v1 Raw/P0 ratios at 32 MiB were computed post hoc
from the same six pairs with `counts.py`. The P0 ordinal control indexes
an already extracted array. The candidate reads and widens a record
from the verified index on each access. See the [production lookup
control](../../../tools/repository-pack-v1-bench/PathReads.cs#L112-L133).

| Mode | Workload | Suite | Ordinal | Verify allocation | Rebuild allocation | Rebuild CPU |
|---|---|---|---:|---:|---:|---:|
| JIT | mixed | BLAKE3 | 2.53 [0.82–4.06] | 2.75 [2.58–2.78] | 1.49 [1.46–1.50] | 0.84 [0.75–0.89] |
| JIT | mixed | SHA-256 | 3.27 [1.92–9.89] | 2.55 [2.50–2.66] | 1.47 [1.42–1.49] | 0.90 [0.50–2.35] |
| JIT | dense | BLAKE3 | 3.56 [1.50–5.47] | 1.46 [1.45–1.46] | 1.10 [1.10–1.10] | 5.40 [3.39–9.92] |
| JIT | dense | SHA-256 | 2.64 [1.71–3.72] | 1.39 [1.38–1.39] | 1.09 [1.09–1.09] | 6.21 [2.11–13.26] |
| AOT | mixed | BLAKE3 | 2.53 [1.23–6.89] | 2.73 [2.70–2.79] | 1.49 [1.49–1.51] | 0.87 [0.67–1.38] |
| AOT | mixed | SHA-256 | 1.83 [1.32–9.52] | 2.53 [2.53–2.56] | 1.47 [1.43–1.49] | 0.90 [0.51–1.61] |
| AOT | dense | BLAKE3 | 1.55 [0.98–3.10] | 1.46 [1.46–1.46] | 1.10 [1.10–1.10] | 4.17 [1.85–10.61] |
| AOT | dense | SHA-256 | 1.86 [1.32–8.12] | 1.39 [1.38–1.39] | 1.09 [1.09–1.10] | 4.49 [3.83–6.26] |

At N = 177 the materialized ordinal control cost 0.752× [0.297–1.558]
on JIT and 0.586× [0.364–0.767] on NativeAOT for 8N additional
bytes. On JIT BLAKE3 mixed, changing from 17 to 3 Raw packs changed
candidate Verify allocation totals from 5.44 to 1.84 MiB. This is
consistent with allocating scratch per pack. Test bounded scratch reuse
across packs and transient materialization for repeated access separately.
Cumulative allocations and maximum live capacity measure different things.

### Density regression for #144

The smallest reproducer in this matrix uses 65,537 distinct eight-byte
Raw objects, BLAKE3, a 32 MiB target and portable CRC. The first file hits the count ceiling.
The second has one frame. Total payload is only 524,296 bytes.
Rebuild v1/P0 took 3.80× [2.06–7.41] and 2.90× [1.20–9.45]. The SHA-256
control and verification costs are in the density table above. This
stress case does not estimate normal CDC density.

A separate **post-hoc counts-only** run `REPO-PACK-001/RUN-20261230-007-0693cb2-linux-x64` used
the JIT binary from 005. [Script](data/REPO-PACK-001-20261230-001/trace_dense.py) and
[raw run-length-encoded read extents](data/REPO-PACK-001-20261230-002/dense.json)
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

* This record covers clean runs 005 and 006 and diagnostic 007 only.
  [The previous series](REPO-PACK-001-EVIDENCE-20261230-001.md)
  used the earlier decoder. The binary aggregate also changed with the
  rebuild. Do not compare its speeds across revisions as identical input.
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
  succeeded. Cold runs, short batches and outliers in 005 and 006 remain
  in their original lanes.
* Diagnostic pilots 991 and 992 exposed the warmup reader probing EOF.
  The parser now distinguishes warmup from the final two passes and
  requires positive reads and complete coverage in those passes. Pilot
  993 passed. No syscall-traced execution supplies timings.

| File or projection | SHA-256 |
|---|---|
| `jit/manifest.json` | `87b8ec6fecea89a7c58d12923592fd56d365b1936341521b236b26ee65c641f3` |
| `jit/raw.jsonl.gz` | `0f79562401540d97b2702d58db506d0d56d70dfa0d18ecbeaa95186895527620` |
| `aot/manifest.json` | `447fda67ab160038cf1343c13fb92534e3b75c3fc98d9b575839ef988ce4d97c` |
| `aot/raw.jsonl.gz` | `861ea111d57c71208b5e420043bdf950dfcda9e47abab4a6810c0178d6dd500d` |
| `verification.json` | `50835271e188d762ccb135963017b0baf286c5a34f4aeb80a18fabc774741f59` |
| `dense.json` | `636e4eb6f2e1469045c7e14b4138641080aa6bbddf4e3745802756552586b996` |
| Common projection | `a91a18b0fd32a100522444b748c9770ea3f50636354eb35d6e6c3d178a951e99` |

The [projection](data/REPO-PACK-001-20261230-002/common.json) covers the common, deterministic
parts of the two runs. The [reproduction guide](data/REPO-PACK-001-20261230-002/README.md)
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
