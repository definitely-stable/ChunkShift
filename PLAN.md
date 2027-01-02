# ChunkShift implementation plan

Status: Active  
Last reviewed: 2027-01-02 (Repository qualification)

Program order: [ROADMAP.md](ROADMAP.md)  
Release policy: [docs/RELEASES.md](docs/RELEASES.md)  
Publication repository: [MrFr3di/ChunkShift](https://github.com/MrFr3di/ChunkShift) (packages, releases, changelog)

Normative architecture:

- [RFC-0001 — Target Architecture](docs/architecture/RFC-0001-target-architecture-2026.md)
- [RFC-0002 — Embedded Scanner / ASP.NET Boundary](docs/architecture/RFC-0002-embedded-sdk-aspnet-core.md)
- [RFC-0003 — Core-first Public Release](docs/architecture/RFC-0003-core-first-release.md)
- [RFC-0004 — Product concerns deliberately outside Core 0.1.0](docs/architecture/RFC-0004-core-0.1-deferred-product-concerns.md)

This file owns **milestone deliverables, tests, benchmarks and exit criteria**. Detailed implementation acceptance belongs in the linked GitHub issue.

## 1. Package boundary

First public release, published on 2026-09-27 from the publication repository:

```text
ChunkShift 0.1.0
```

Core 0.1.0 contains:

- deterministic chunking and hashing;
- raw bounded-memory scanner;
- CSM creation;
- concrete streaming CSM reader;
- CSM verification;
- stable identities/profile semantics;
- CLI workflows that exercise those Core capabilities.

Deferred to `ChunkShift.Patching`:

- compare/diff;
- reuse-analysis product APIs;
- CSP create/apply;
- exact reconstruction from base + patch.

Repository and any dedicated ASP.NET package remain later independent tracks.

## 2. Global invariants owned by RFCs

Milestones must preserve the RFC contracts, especially:

- persistent identities are 256-bit;
- HashSuite and chunking profile are orthogonal;
- source Stream ownership remains with the caller in Core;
- processing is streaming/bounded-memory;
- identical semantic profile + bytes + HashSuite yields deterministic results;
- physical representation fields do not leak into logical identity;
- no public strategy-interface zoo without measured substitution need.

Do not duplicate detailed byte layouts here; reference the governing RFC/spec.

## 3. M0 foundation — complete

Issues: [#2](https://github.com/definitely-stable/ChunkShift/issues/2), [#3](https://github.com/definitely-stable/ChunkShift/issues/3).

Evidence already delivered:

- full-value-space `Hash256`;
- `HashSuiteId` and logical identity types;
- semantic ProfileFingerprint candidate;
- BLAKE3/SHA-256 reference hashing path;
- BenchmarkDotNet microbenchmarks;
- deterministic synthetic corpus/mutations;
- portable x64/ARM64 lab result format.

M0 is a foundation, not final performance/profile evidence.

## 4. Preparation — [#33](https://github.com/definitely-stable/ChunkShift/issues/33)

Goal: correct confirmed M0 defects and make Core-first execution unambiguous before M1.

Deliverables:

- exact lexical integer canonicalization for profile semantics;
- explicit numeric resource bounds and regression vectors;
- experiment fingerprint bound to corpus generator/version/size/seed;
- source/target and ordered chunk-sequence evidence digests;
- unique missing-payload metric distinct from actual CSP bytes;
- individual measurement samples retained;
- RFC-0003 and synchronized Core-first roadmap/issues;
- [#4](https://github.com/definitely-stable/ChunkShift/issues/4)/[#5](https://github.com/definitely-stable/ChunkShift/issues/5)/[#16](https://github.com/definitely-stable/ChunkShift/issues/16) implementation-ready.

Exit:

- regression tests cover each confirmed defect;
- no release dependency on [#7](https://github.com/definitely-stable/ChunkShift/issues/7)/CSP remains in [#8](https://github.com/definitely-stable/ChunkShift/issues/8)/[#9](https://github.com/definitely-stable/ChunkShift/issues/9)/[#17](https://github.com/definitely-stable/ChunkShift/issues/17);
- [#4](https://github.com/definitely-stable/ChunkShift/issues/4) is the next critical-path implementation issue.

## 5. M1 semantic preflight — complete

Before kernel implementation, freeze the **measurement and semantic oracle**, not the optimized implementation.

Required outcomes:

- ProfileFingerprint v1 independent from content HashSuite;
- profile-aware experiment identities;
- occurrence-aware Boundary Survival;
- sequence-aware Resynchronization Distance;
- actual random-rewrite changed-byte denominator;
- Int64 benchmark offsets;
- automated x64/ARM64 deterministic evidence comparison;
- exact [FastCDC candidate semantics](docs/architecture/FASTCDC-V1-CANDIDATE.md) and pinned GEAR table;
- CSM zero-only semantic-feature rule, strict section state machine and CRC-32C contract;
- broader official BLAKE3 boundary vectors.

Deferred intentionally:

- incremental vs one-shot chunk cryptographic hashing -> benchmark in #4;
- ChunkerId/ManifestSchemaVersion/nullability public-surface cleanup -> #6 (done by #63: unused types removed, IDs are non-nullable reference value objects);
- final real version-pair corpus decision -> #8.

Exit met by PR #38: #4 can be implemented without choosing any known hidden persisted semantic or relying on the previously identified false metrics.

## 6. Core kernels — complete ([#4](https://github.com/definitely-stable/ChunkShift/issues/4))

Goal: one canonical deterministic chunk/hash kernel used by every later Core path.

Deliverables:

- scalar FastCDC reference candidate;
- fixed-size reference;
- HashSuite dispatch for BLAKE3-256 and SHA-256;
- profile parameter validation;
- deterministic chunk boundary/ID records suitable for scanner and CSM sinks;
- benchmark adapters into the M0 lab.

Required correctness:

- empty, tiny, exact-boundary and max-boundary inputs;
- zero/random/repeated/low-entropy/compressed-like inputs;
- one-byte and randomized short-read segmentation;
- seekable/non-seekable input;
- same boundaries/IDs independent of read segmentation;
- scalar/optimized backends must match exactly;
- no mandatory per-byte virtual/interface dispatch;
- bounded buffering.

Required measurements:

- 64/128/256 KiB candidates compared by measured mean (see §11 calibration rule);
- fixed-size baseline;
- BLAKE3 vs SHA-256;
- throughput, CPU, allocations, bytes copied;
- chunk-size distribution/max-cut;
- reuse, Boundary Survival, Resynchronization Distance and Change Amplification;
- x64/ARM64 output digests.

Exit:

- canonical scalar behavior is normative enough for [#5](https://github.com/definitely-stable/ChunkShift/issues/5)/[#16](https://github.com/definitely-stable/ChunkShift/issues/16);
- no optimized backend is accepted unless it matches reference vectors.

## 7. CSM candidate — complete via PR #52 ([#5](https://github.com/definitely-stable/ChunkShift/issues/5))

Goal: streaming binary manifest create/read/verify over the [#4](https://github.com/definitely-stable/ChunkShift/issues/4) canonical kernel.

Deliverables:

- standalone CSM candidate specification;
- writer/finalization path;
- concrete streaming reader;
- verification path;
- canonical ManifestId calculation;
- bounded resource limits;
- golden vectors.

Tests must include:

- empty/small/large manifests;
- truncation at every structural boundary;
- CRC/checksum corruption where applicable;
- checked arithmetic/overflow;
- impossible counts/lengths;
- unknown required feature rejection;
- unknown optional physical section handling;
- ManifestId invariance under allowed physical block/index differences;
- source larger than working memory through streaming create/read path.

Independent evidence:

- vectors contain enough information for an independent decoder/checker;
- before Core 0.1.0, at least one small independent vector verifier/generator must validate the frozen fixtures.

Status: delivered on `main` for the current candidate by the [#68](https://github.com/definitely-stable/ChunkShift/issues/68) evidence stage — independent stdlib-only Python decoder over committed `vectors.json` (PR #73), deterministic mutational reader fuzzing with differential comparison against that decoder (PR #74), cancellation on every manifest API (PR #71) and a 4 GiB source under a 128 MiB cgroup limit in heavy validation (PR #76). The fixtures must be re-verified once #9 freezes CSM v1.

## 8. Raw scanner — complete ([#16](https://github.com/definitely-stable/ChunkShift/issues/16))

Goal: make Core useful without manifest materialization.

[#20](https://github.com/definitely-stable/ChunkShift/issues/20) selected callback + borrowed contiguous memory as the public shape.

Required semantics/tests are owned by RFC-0002/[#16](https://github.com/definitely-stable/ChunkShift/issues/16) and include:

- caller-owned source;
- sequential ordered callbacks;
- borrowed-memory lifetime;
- callback backpressure;
- cooperative cancellation;
- callback exception propagation;
- no post-callback retention without copy;
- one-byte/random short reads;
- non-seekable sources;
- bounded read-ahead;
- no concurrent source use;
- unspecified post-failure Stream.Position.

Additional Core release requirement:

- heavy validation installs the produced NuGet package into a clean NativeAOT consumer and executes real scanning with both BLAKE3 and SHA-256;
- primitive-only AOT smoke is not sufficient once scanner exists.

Status: delivered by PR #61 (`tests/ChunkShift.PackageSmoke`: JIT in CI, JIT + NativeAOT on x64/ARM64 in heavy validation, NativeAOT in release).

## 9. Scanner API bake-off — complete ([#20](https://github.com/definitely-stable/ChunkShift/issues/20))

Compare prototypes sequentially rather than running a maximal matrix immediately.

Phase 1 quickly eliminates clearly worse shapes using representative memory/file/short-read/slow-consumer scenarios.

Finalists then run the full matrix:

- callback push vs pull reader;
- contiguous vs segmented payload;
- Task vs ValueTask handler;
- public delegate vs direct sink;
- FileStream/MemoryStream/non-seekable/short-read;
- ASP.NET Body vs BodyReader adapter;
- x64/ARM64 and JIT/AOT where practical.

Measure throughput, CPU, allocations, copy bytes, first-chunk latency, cancellation latency and bounded read-ahead.

When measured differences are inside calibrated noise, choose the simpler contract.

## 10. Minimal public Core API — [#6](https://github.com/definitely-stable/ChunkShift/issues/6)

After [#5](https://github.com/definitely-stable/ChunkShift/issues/5)/[#16](https://github.com/definitely-stable/ChunkShift/issues/16)/[#20](https://github.com/definitely-stable/ChunkShift/issues/20) (all complete), freeze the smallest candidate API needed by real consumers. The API surface decisions of [#63](https://github.com/definitely-stable/ChunkShift/issues/63) are applied (PRs #95, #96: unreachable types removed, reference-type IDs, Int64/Int32 integer model, synchronous argument validation, Shipped/Unshipped policy in docs/RELEASES.md §8.1). [#65](https://github.com/definitely-stable/ChunkShift/issues/65) is decided by [RFC-0004](docs/architecture/RFC-0004-core-0.1-deferred-product-concerns.md): no progress, compression, signature or anti-rollback surface in Core 0.1.0, and nothing reserved. The symbol-by-symbol audit is [CORE-0.1-API-FREEZE.md](docs/architecture/CORE-0.1-API-FREEZE.md). Its same-commit evidence run (§6) passed on the PR #104 merge ref, and #6 is closed. Closing #6 does not move entries to `PublicAPI.Shipped.txt`; that happens only in the first release PR.

Acceptance:

- no redundant public interface/registry layer;
- ownership/disposal/cancellation documented;
- no public implementation tuning knobs without evidence;
- PublicAPI analyzer baseline updated intentionally;
- clean NuGet consumer compiles/runs;
- trim/NativeAOT warnings are zero for supported Core scenario.

## 11. Core release evidence

### [#8](https://github.com/definitely-stable/ChunkShift/issues/8) — profile bake-off

Dependencies: [#3](https://github.com/definitely-stable/ChunkShift/issues/3), [#4](https://github.com/definitely-stable/ChunkShift/issues/4). Patching is not a dependency.

Use both synthetic + real/local product corpus evidence. Compare at least 64/128/256 KiB mean classes and the required CDC/reference candidates.

Calibration rule (full text: [M0-LAB.md](docs/benchmarks/M0-LAB.md#mean-chunk-size-versus-target)):

- compare **actual measured means**, reported per corpus next to each result;
- where a candidate's parameters allow (fixed-size baseline, other CDC algorithms), calibrate it to a close measured mean of the candidate it is compared against on the same corpus;
- **never treat the nominal target as the actual mean** — the FastCDC M1 candidate measures roughly 1.1–1.3× its power-of-two target on real-like data and up to 4× on degenerate input, and cannot be tuned continuously, so exact equal-mean calibration is not always reachable; pair the closest measured means and state the ratio.

Lab infrastructure for this is complete ([#67](https://github.com/definitely-stable/ChunkShift/issues/67)): streaming-kernel lane (PR #77), profile-derived maximum (PR #78), per-profile resync coverage, mean/target ratio and sample spread (PR #84), bytes copied (PR #87), same-commit comparison (PR #88), boundary-scan hardware-counter evidence (PR #92) and per-experiment process isolation (PR #93). Remaining #8 inputs are the real version-pair corpus and a broader matrix with repeated traces. The #99 pre-freeze note ([CDC-PREFREEZE-DECISION-2026-09.md](docs/benchmarks/CDC-PREFREEZE-DECISION-2026-09.md)) keeps the current Gear prefix semantics, bounds the boundary-scan Amdahl ceiling and adds the `prefreeze` scorecard with a real-corpus manifest (calibration/holdout split) that #8 runs on real multi-version traces. #99 is complete on semantics. Its §11 moves corpus acquisition, the calibration/holdout run, size selection, the stable ProfileId and the default to #8. Warmed-prefix stays lab-only unless the holdout meets the §3 revisit rule.

Output is the selected Core 0.1.0 profile semantics/ProfileId plus evidence, not a package release by itself.

### [#17](https://github.com/definitely-stable/ChunkShift/issues/17) — direct ASP.NET Core host proof

Dependencies: [#5](https://github.com/definitely-stable/ChunkShift/issues/5), [#16](https://github.com/definitely-stable/ChunkShift/issues/16), [#20](https://github.com/definitely-stable/ChunkShift/issues/20).

Before Core release validate:

- request Body streaming larger than RAM;
- non-seekable/short-read/trickle input;
- RequestAborted propagation;
- handler cooperation/non-preemption;
- backpressure;
- middleware byte transformation/decompression semantics;
- CSM artifact response/range/resource ownership where applicable;
- Body vs BodyReader adapter evidence.

CSP/Patching delivery is deferred.

### [#9](https://github.com/definitely-stable/ChunkShift/issues/9) — publication baseline handoff (complete)

The Core source contract frozen on `main` by #6, #8 and #17 was ported to the publication repository, [MrFr3di/ChunkShift](https://github.com/MrFr3di/ChunkShift), and released there as ChunkShift `0.1.0` on 2026-09-27. Issue #9 is closed here as moved; the release gate itself ran in the publication repository.

What shipped unchanged from this repository's source contract:

- the reviewed Core public API from #6 (124 PublicAPI entries);
- CSM v1 semantics, fixtures and independent verifier/fuzz evidence;
- stable HashSuite IDs/domains/default behavior;
- the stable FastCDC ProfileId/ProfileFingerprint/semantics frozen by #8;
- scanner ownership, borrowed-memory, cancellation and short-read semantics.

The port was checked for semantic equivalence: packages built from this repository and from the publication repository produce identical package-smoke evidence (chunk-ID sequences, `ManifestId`, `FileDigest` for both HashSuites, BIDX/no-BIDX).

The publication repository shipped Core 0.1.0 directly without a preview (#69). The engineering CLI remains unpublished. #647 advanced both engineering projects to the shipped 0.1.1 surface in `PublicAPI.Shipped.txt` and `PackageValidationBaselineVersion`.

This repository does not publish NuGet packages, create release tags or cut releases. Local `dotnet pack`, package-consumer and NativeAOT runs remain engineering validation only. Porting rules are in [CONTRIBUTING.md](CONTRIBUTING.md#porting-to-the-publication-repository).

CSP/Patching was not part of the publication gate.

## 12. Patching — [#7](https://github.com/definitely-stable/ChunkShift/issues/7)

**Release checkpoint (2026-11-23):** `ChunkShift` and `ChunkShift.Patching` **0.1.1** have been published from the publication repository. Engineering #251 research, #140 CLI and #470 PublicAPI gates have completed. The CLI remains an engineering deliverable. See the [completion record](docs/architecture/ENGINEERING-CHECKPOINT-20270101.md) for the clean-consumer evidence for #7 and the independent scanner gate for #137. The first-release instructions below are historical.

**0.1.2 development.** Core, Patching and Repository share `Blake3` 3.1.0.
Patching on `net10.0` and the zstd probes use `ZstdSharp.Port` 0.9.1.
Patching on `net11.0` uses the inbox `System.IO.Compression` Zstandard codec.
See [Patching decisions D5–D8](docs/architecture/PATCHING-DECISIONS.md#d5-zstdsharpport-and-inbox-net-11-zstandard),
[hash, codec and raw-pack compatibility](docs/research/results/SDK012-ALLOC-001-EVIDENCE-20261230-001.md)
and [integrity verification allocations](docs/research/results/SDK012-ALLOC-002-EVIDENCE-20261230-001.md).
Both build projects now validate against published 0.1.1 (#647). The existing Core 0.1.0 binary compatibility checks still apply.

Started from the frozen Core source contract/evidence on `main` (#6, #8 and #17). Patching is developed here and ported to the publication repository only when its own evidence and compatibility fixtures are ready.

Deliverables:

- compare/diff and reuse analysis;
- base chunk locator;
- declarative CSP;
- CSP v1 specification: [CSP-V1-CANDIDATE.md](docs/architecture/CSP-V1-CANDIDATE.md), frozen 2026-09-28 with its fixtures and independent decoder (shape decided 2026-09-27: raw and zstd-against-base-chunk payload entries);
- implementation decisions and their evidence: [PATCHING-DECISIONS.md](docs/architecture/PATCHING-DECISIONS.md);
- patch creation/application;
- exact reconstruction;
- final target verification;
- safe publication behavior.

Evidence:

- wrong base/corrupt patch never publishes an unverified target;
- memory/temp/index behavior is explicit;
- actual CSP bytes recorded by the lab;
- compare against full target delivery and xdelta3 on identical file pairs;
- publish Patching only when its own compatibility fixtures are ready.

Historical first-release experiment map (ROADMAP records the current next gate):

Historical Patching order (2026-11-17): the first-release research owners selected **CSP v1 / no first-release vNext** in the [#251 architecture synthesis](docs/architecture/PATCHING-FIRST-RELEASE-RESEARCH-FREEZE-20261117.md), with conditional #262 **DEFER** for first release. Subsequently #251, #140 and #470 were closed and Patching 0.1.1 shipped from the separate publication repository. These steps do not authorize publishing the CLI or creating a public Repository API. Core maintenance remains parallel.

| ExperimentId | Issue | Question | Exit item |
| --- | --- | --- | --- |
| `PATCH-ENC-003` | #179 | dictionary loading mode and caps vs the create peak (D8, D17) | done: ADOPT ([record](docs/research/results/PATCH-ENC-003-EVIDENCE-20260929-001.md)); A2 of `PATCH-APPLY-001` holds ([record](docs/research/results/PATCH-APPLY-001-EVIDENCE-20260929-001.md)) |
| `PATCH-APPLY-002` | [#182](https://github.com/definitely-stable/ChunkShift/issues/182) | cheaper re-chunk check and apply pipeline (D13, #168) | yes; the check lanes run as `PATCH-APPLY-003` |
| `PATCH-APPLY-003` | [#182](https://github.com/definitely-stable/ChunkShift/issues/182) | the check lanes with win-x64 on a GitHub runner (D13, #168) | yes: A2 ADOPT ([record](docs/research/results/PATCH-APPLY-003-EVIDENCE-20260929-001.md)); A1a built, and rule 2 does not hold on lane `boundary` ([record](docs/research/results/PATCH-APPLY-003-EVIDENCE-20260930-001.md)) |
| `PATCH-ENC-004` | [#181](https://github.com/definitely-stable/ChunkShift/issues/181) | same-bytes create throughput: base-window cache, bounded parallel encoding | done: ADOPT H2-W2 workers; H1 cache REJECT ([record](docs/research/results/PATCH-ENC-004-EVIDENCE-20261001-001.md)) |
| `PATCH-ENC-005` | [#181](https://github.com/definitely-stable/ChunkShift/issues/181) | dictionary-candidate search: ranking, resemblance sketches, level ladder (D15) | done: REJECT; G2 MISS and H6-O fixed-evaluation guard MISS; H5-F/H6-P/H8 STOPPED; full Phase B forbidden; D15 unchanged ([final record](docs/research/results/PATCH-ENC-005-H6O-EVIDENCE-20261004-001.md)) |
| `PATCH-GAP-001` | [#183](https://github.com/definitely-stable/ChunkShift/issues/183) | size gap to `zstd --patch-from`, bsdiff, HDiffPatch, Zucchini | **first-release DEFER / #183 closed**: G1/G3/G4-BCJ below format gate or regressed; HDiffPatch external reference only; Zucchini unrun after 85.45 GiB hosted disk capacity failed 100 GiB prerequisite. Conditional interaction NOT_TRIGGERED. [Final evidence](docs/research/results/PATCH-GAP-001-FIRST-RELEASE-CLOSEOUT-20261104-001.md) |
| `PATCH-TREE-001` | [#184](https://github.com/definitely-stable/ChunkShift/issues/184) | update sets: cross-file base reuse, tree manifest | **first-release DEFER / #184 closed**: retain per-file CSP v1; no portable tree manifest/cross-file source or first-party atomic publisher. [Final evidence](docs/research/results/PATCH-TREE-001-FIRST-RELEASE-CLOSEOUT-20261101-001.md) |
| `TRUST-SIG-001` | [#185](https://github.com/definitely-stable/ChunkShift/issues/185) | detached trust envelope and update policy (RFC-0004 §4–§5) | **architecture-only ADOPT / #185 closed**: host-owned detached trust boundary under accepted [RFC-0006](docs/architecture/RFC-0006-patching-distribution-trust-boundary.md); no first-party signer, updater or embedded CSP signatures |

### Patching Research Freeze — [#251](https://github.com/definitely-stable/ChunkShift/issues/251)

The first-release research gate #251 **was completed and closed** before CLI/PublicAPI/publication compatibility decisions. Required owning issues #181/#183/#184/#220/#150/#222/#221/#223/#224/#225/#185 all have durable first-release dispositions; conditional #262 is DEFER for the first release and remains PLANNED for later research. No two independently admitted, non-composable new persisted factors trigger a mandatory interaction study. A future candidate needs its own accepted RFC and evidence before modifying CSP v1 or a published contract.

The [source-bound synthesis](docs/architecture/PATCHING-FIRST-RELEASE-RESEARCH-FREEZE-20261117.md) answers the research question: **retain CSP v1 for the scoped first Patching release; no decision-grade additional family warrants vNext.** The synthesis was accepted in PR #459 and #251 closed. It **unblocked** the separately completed #140 CLI and #470 PublicAPI gates; it did not itself publish a package.

### Parallel Core 0.1.1 maintenance track — [#152](https://github.com/definitely-stable/ChunkShift/issues/152)

Core and Patching 0.1.1 are published. Retain the original experiment names. Further work under #152 needs its own evidence against the current baseline.

Default rule:

```text
same shipped API behavior
same CSM v1 bytes/semantics
same fastcdc.gear.chunkshift.v1.64k semantics
same HashSuite IDs/digests
same ChunkId/ManifestId/FileDigest
better implementation/hardening only when evidence justifies it
```

Workstreams:

- [#127](https://github.com/definitely-stable/ChunkShift/issues/127) — managed vs native BLAKE3 backend, with end-to-end + NativeAOT/RID gate;
- [#137](https://github.com/definitely-stable/ChunkShift/issues/137) — scanner property/differential fuzzing;
- [#153](https://github.com/definitely-stable/ChunkShift/issues/153) — frozen-profile FastCDC/scanner backend, I/O topology and pooled raw-buffer hygiene;
- [#154](https://github.com/definitely-stable/ChunkShift/issues/154) — CSM reader/writer ManifestId batching, decode/LOH/batch/CRC evidence;
- [#135](https://github.com/definitely-stable/ChunkShift/issues/135) — optional secondary scanner API research; **not** a 0.1.1 gate and “ship none” is valid;
- [#186](https://github.com/definitely-stable/ChunkShift/issues/186) — additive entry points, each only with a named consumer: integrity-only verification guided by the manifest (`CORE-VERIFY-001`), hash-free boundary scanning (`CORE-BOUNDARY-001`), `ReadOnlyMemory<byte>` and file-handle sources (`CORE-SOURCE-001`).

#153 also carries `CORE011-SCAN-007` (exact speculative parallel cutting of a seekable source) and `CORE011-JIT-001` (tiers, PGO and NativeAOT for short-lived processes).

Candidate classes: S (same semantics, internal), A (additive API), B (breaking API), P (new persisted semantics). No class B change was found to be needed for speed. Candidates that parallelize inside one operation must also beat running several files concurrently (the #152 multi-file lane).

New CDC semantics such as RepMaxCDC stay under [#14](https://github.com/definitely-stable/ChunkShift/issues/14)/[#136](https://github.com/definitely-stable/ChunkShift/issues/136) with a new candidate identity. They do not mutate the shipped FastCDC profile.

A Core optimization is releasable only after validation against the 0.1.1 package and API baseline, continued 0.1.0 compatibility, byte-identical CSM/golden evidence, x64/ARM64 semantic parity and the relevant JIT/NativeAOT checks. Release-worthy changes are ported separately to the publication repository; this engineering repository does not publish 0.1.1.

Execution and results are indexed through [docs/research/README.md](docs/research/README.md) and [docs/research/EXPERIMENT-INDEX.md](docs/research/EXPERIMENT-INDEX.md); decision-bearing experiments must retain ExperimentId/RunId/EvidenceId linkage.

## 13. Later tracks

Repository remains downstream of the useful local Patching loop, but its implementation gates are now explicit enough to prevent an early pack/index format from hardening the wrong assumptions. Update sets ([#184](https://github.com/definitely-stable/ChunkShift/issues/184)) and the trust-envelope RFC ([#185](https://github.com/definitely-stable/ChunkShift/issues/185)) are design inputs to it.

### R0 — Repository publication/correctness preflight (before M5 implementation)

Accepted in #475, [Repository R0 preflight](docs/architecture/REPOSITORY-R0-PREFLIGHT-20261124.md), governed by accepted RFC-0001 §12. Define logical-vs-physical identity, publication/ref CAS, reader and live-writer retention, crash/durability tiers and preregistered benchmark criteria. Run an independent-from-production abstract state-model oracle with GitHub-hosted Linux/Windows tests. Model acceptance is **not** proof of real filesystem crash safety. Do not freeze Pack v1 or publish Repository API in R0.

The [Repository checkpoint](docs/architecture/REPOSITORY-ENGINEERING-CHECKPOINT-20270102.md) records internal acceptance, scale limits and outstanding M5–M7 work. See the [pack qualification checklist](docs/architecture/REPOSITORY-PACK-QUALIFICATION-10.md) for the #133 ingest result and the remaining #138 and #144 decisions.

### M5 — Repository foundation

Parent: [#10](https://github.com/definitely-stable/ChunkShift/issues/10)

Key gates:

- [#133](https://github.com/definitely-stable/ChunkShift/issues/133) — logical `ChunkObjectKey` + crash-safe ingest;
- [#138](https://github.com/definitely-stable/ChunkShift/issues/138) — post-dedup physical compression evidence;
- [#144](https://github.com/definitely-stable/ChunkShift/issues/144) — Pack v1: separate PackId/PackDigest, self-index, fixed tail, bounded writer/rebuild;
- [#146](https://github.com/definitely-stable/ChunkShift/issues/146) — locality/multi-location evidence before physical layout assumptions freeze.

Implementation sequence and gates: [Repository execution roadmap (2026-11-25)](docs/architecture/REPOSITORY-EXECUTION-ROADMAP-20261125.md). Finite stage session is the correctness baseline; prioritize private raw pack construction and measured elimination of loose staging before continuous scheduler tuning. R1-C durability probes can proceed independently, but durable promotion is gated.

Exit: immutable Pack v1 is independently readable, hostile-input hardened and sufficient to rebuild derived location data.

### M5 — Global index/catalog

Parent: [#11](https://github.com/definitely-stable/ChunkShift/issues/11)

Key gates:

- [#145](https://github.com/definitely-stable/ChunkShift/issues/145) — SoA GlobalIndex v1, PackOrdinal interning, immutable bounded segments and 1B-scale evidence;
- [#139](https://github.com/definitely-stable/ChunkShift/issues/139) — exact immutable physical verification-cache/trust semantics;
- [#146](https://github.com/definitely-stable/ChunkShift/issues/146) — sparse alternate physical locations where measured useful.

Exit: exact point + BatchLocate lookup, immutable CatalogGeneration/ref-CAS publication, concurrent-writer recovery and pack-derived rebuild.

### M6 — lifecycle

Parent: [#12](https://github.com/definitely-stable/ChunkShift/issues/12)

Gate: [#147](https://github.com/definitely-stable/ChunkShift/issues/147) — external-memory reachability, generation retirement, reader/writer safety and copy-through repack.

Exit: injected crashes leak at worst; no reachable logical chunk loses its last valid published location.

### M7 — remote distribution

Parent: [#13](https://github.com/definitely-stable/ChunkShift/issues/13)

Key gates:

- [#134](https://github.com/definitely-stable/ChunkShift/issues/134) — logical byte range -> ChunkSlice;
- [#148](https://github.com/definitely-stable/ChunkShift/issues/148) — multi-source reconstruction, BatchLocate, location selection, PackFetchPlan, bounded execution/retries.

Exit: HTTP static/CDN, S3-compatible and R2 restore/distribution complete with bounded request amplification and exact verification; no special ChunkShift server protocol.

Other later tracks:

- [#18](https://github.com/definitely-stable/ChunkShift/issues/18) — optional ASP.NET package only if repeated integration behavior justifies one;
- [#14](https://github.com/definitely-stable/ChunkShift/issues/14) — research CDC/index/filter candidates; no promotion without normal evidence gates.

## 14. Benchmark and corpus policy

The checked-in synthetic corpus is a deterministic smoke/evidence layer.

Release/profile decisions require local/licensable real workloads, including representative .NET/application artifacts where possible. Large corpora are not committed to Git; their manifests record provenance, size, digest and generation/source definition.

Result evidence must preserve:

- experiment/corpus definition fingerprint;
- actual source/target digest;
- ordered chunk-sequence digest;
- individual measurement samples;
- platform/runtime metadata.

Same-process peak RSS is not sufficient for a release-sensitive memory conclusion; streaming/file scenarios use isolated process evidence when that decision matters (`lab ... --isolate`, PR #93).

## 15. Runtime support

.NET 10 remains the recommended LTS runtime. Development requires the .NET 11
SDK selected by [global.json](global.json). Running the full test suite also
requires the .NET 8 and .NET 10 runtimes.

`net8.0` remains a package compatibility target while useful, but runtime compatibility must not be described as vendor support. See [docs/SUPPORT.md](docs/SUPPORT.md) for the Microsoft lifecycle date and tested-platform matrix.
