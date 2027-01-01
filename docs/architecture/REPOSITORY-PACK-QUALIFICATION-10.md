# Repository pack qualification

**2027-01-01 · Candidate retained · Freeze deferred.** Review of
`6d0da83ea93154a82ad5f9425b58c99cae2ca791`. The table numbers follow
the issue checklists. **Covered** means implementation and tests or
the stated prior experiment address the criterion within their stated
limits. **Partial** identifies the missing step. A test path describes
what to review. Only the checks under [replay](#independent-replay)
were run for that review. The [#133 follow-up](../research/results/REPO-INGEST-004-EVIDENCE-20270101-001.md)
records the separate implementation revision and contention screen.
The [recovery contract](REPOSITORY-MANAGED-INGEST-133.md), accounting and
populated-root checks below are later follow-ups. Each study names its
own run and source revision.

[PLAN §13](../../PLAN.md#13-later-tracks), the
[Repository roadmap](../../ROADMAP.md) and
[RFC-0001 §12](RFC-0001-target-architecture-2026.md#12-repository-architecture)
separate pack creation, catalog publication, placement and retirement.
[RFC-0004 §3](RFC-0004-core-0.1-deferred-product-concerns.md#3-compression)
keeps compression physical. The candidate remains internal. Direct A,
Fixed24, strict deduplication and the current defaults stay in place.

## #133 · Logical ingest

[Issue](https://github.com/definitely-stable/ChunkShift/issues/133) ·
[Stage ownership](REPOSITORY-R1B1-STAGE-RECONCILIATION-20261124.md) ·
[Finite sessions](REPOSITORY-R1B2B-INGEST-SESSION-20261125.md) ·
[Pack implementation](PACK-V1-CANDIDATE.md#7-implementation-profile-informative) ·
[Generations](REPOSITORY-GENERATIONS-CANDIDATE.md) ·
[Ordinary ingest](REPOSITORY-INGEST-CONVERGENCE-133.md)

| Criterion | Status | Evidence and remaining boundary |
|---|---|---|
| 1. Suite and digest | Covered | [ChunkObjectKey](../../src/ChunkShift.Repository/ChunkObjectKey.cs), [stage separation](../../tests/ChunkShift.Repository.Tests/VerifiedStageSetTests.cs). Equal digest bytes in two suites have independent ownership. |
| 2. State and visibility | Covered | [PackIngest](../../src/ChunkShift.Repository/Packs/PackIngest.cs) seals, flushes, closes and verifies before no-replace installation. [RepositoryStore](../../src/ChunkShift.Repository/Catalogs/RepositoryStore.cs) publishes the generation at the named ref comparison and replacement. Installed orphans have no membership. |
| 3. Bounded prevalidation | Covered | [Stager](../../src/ChunkShift.Repository/VerifiedChunkStager.cs), [session](../../src/ChunkShift.Repository/IngestSession.cs), [budget tests](../../tests/ChunkShift.Repository.Tests/Packs/PackBudgetTests.cs). Check expected lengths, exact input, hash and independent count and byte limits before success. |
| 4. Concurrent duplicates | Covered for the prototype | [Independent writer tests](../../tests/ChunkShift.Repository.Tests/Catalogs/IngestPublicationTests.cs) stage distinct PackIds on one basis. Duplicate producers converge after CAS and mixed inputs retain every missing frame and CSM. |
| 5. Conflicts and immutable winners | Covered | [Staged corruption](../../tests/ChunkShift.Repository.Tests/VerifiedStageSetTests.cs#L72), [same-ID install race](../../tests/ChunkShift.Repository.Tests/Packs/PackInstallTests.cs#L53), [physical dependencies](../../tests/ChunkShift.Repository.Tests/Catalogs/PublicationTests.cs#L191). No overwrite or reuse by filename alone. |
| 6. Failure and recovery | Covered for injected failures | [Stream faults and cancellation](../../tests/ChunkShift.Repository.Tests/VerifiedChunkStagerTests.cs), [failed ownership](../../tests/ChunkShift.Repository.Tests/StagingFailureOwnershipTests.cs), [waves and dirty directories](../../tests/ChunkShift.Repository.Tests/IngestSessionTests.cs), [install cuts](../../tests/ChunkShift.Repository.Tests/Packs/PackInstallTests.cs), [ref and lost-response tests](../../tests/ChunkShift.Repository.Tests/Catalogs/PublicationFailureTests.cs). Row 4 adds filtered-copy cancellation, lost acknowledgements and recovery. No simulated failure establishes device durability. |
| 7. Durability scope | Covered | [Local install](../../src/ChunkShift.Repository/Packs/PackFile.cs), [R1-C disposition](REPOSITORY-R1C-CLOSEOUT-SYNTHESIS-20261227.md). Windows and Linux require a stable owned namespace and supported same-filesystem primitives. Distinguish process visibility, OS flush and power-loss survival. No device-persistence authority. |
| 8. API boundary | Covered | [Repository project](../../src/ChunkShift.Repository/ChunkShift.Repository.csproj) is non-packable. No public storage-provider family. |
| 9. Throughput, amplification and contention | Covered for the local prototype | [Staging vs direct](../research/results/REPO-INGEST-001-EVIDENCE-20261126-001.md), [range staging](../research/results/REPO-INGEST-002-EVIDENCE-20261126-001.md) and [hosted holdout](../research/results/REPO-INGEST-003-EVIDENCE-20261126-001.md) measure earlier paths. [Concurrent screen](../research/results/REPO-INGEST-004-EVIDENCE-20270101-001.md) measures independent named-ref writers, replay and pack amplification. [Pack accounting](../research/results/REPO-INGEST-005-EVIDENCE-20270101-001.md) measures attributed CPU and exact pack staging lengths. [Live-generation races](../research/results/REPO-INGEST-006-EVIDENCE-20270101-001.md) measure replay, filtered copies, orphan cost and recovery under contention. |
| 10. Integration into #10 | Covered for the prototype | [CDC through generation](../../tests/ChunkShift.Repository.Tests/Catalogs/PublicationTests.cs#L42) binds the identities. The [planner](../../src/ChunkShift.Repository/Catalogs/IngestPublication.cs) selects logical additions on each basis. Row 9 limits the performance claim. |

### Ordinary ingest and explicit placement

The earlier [producer test](../../tests/ChunkShift.Repository.Tests/Packs/PackIngestTests.cs#L148)
feeds one session. The [ref race](../../tests/ChunkShift.Repository.Tests/Catalogs/PublicationFailureTests.cs#L144)
shares a PackId. The new tests race independently installed packs.

`PublishAsync` matches physical descriptors by PackId and preserves
requested alternatives. `PublishIngestAsync` rechecks the full projection
and exact bytes against a pinned basis. A rebase can remove a common
key from a partial copy or reinstate a previously reused key after
manifest-only collection. RFC-0001 §12.7 permits temporary physical
duplication. The named ref determines what readers see.

The [contention protocol](../../tools/repository-pack-lab/V1-INGEST.md)
checks 1, 2 and 4 writers with disjoint, partially shared and identical inputs.
Each case reopens in a fresh process and checks the identities independently
before and after rebuilding the index. This small screen intentionally
leaves full-snapshot verification cost and orphan storage visible.

### Managed ownership and cost

[Managed ingest](REPOSITORY-MANAGED-INGEST-133.md) holds a writer lease
before any installation. The local ref change is the visibility point.
An offline collector requires both positive installation evidence and
absence from all retained histories. An ambiguous installation stays in
place. The [process probe](../../tools/repository-pack-lab/v1_ingest_recovery_process.py)
and [I/O fault study](../../tools/repository-pack-lab/recovery-io/README.md)
exercise interrupted returns and explicit errors. [Short writes](../../tests/ChunkShift.Repository.Tests/Packs/PackDestinationFailureTests.cs)
also cover the destination stream. The pre-existing ownership rules for
caller-managed staging are unchanged.

The pack-only trial isolates hash CPU, duplicates and the high-water mark
of private pack file lengths. The populated-root trial covers two or four
writers in both orders. It returned 40 of 40 proven abandoned packs.
At four writers with identical new keys, newly installed pack bytes per
distinct new logical byte reached 8.418 before recovery. No duplicate
location was made visible. At half overlap up to 194,968 bytes of immutable
metadata remained outside the directly selected sets. That difference is
not proof of ownership or permission to delete. Sampled private bytes
across processes are lower bounds. Neither study measures block allocation
or proves crash durability after power loss.

## #138 · Post-deduplication encoding

[Issue](https://github.com/definitely-stable/ChunkShift/issues/138) ·
[Decision](../research/results/REPO-COMP-138-DECISION-20261227-001.md) ·
[Level and granularity matrix](../research/results/REPO-COMP-001-A2-4D-EVIDENCE-20261227-001.md) ·
[Dictionary holdout](../research/results/REPO-COMP-002-DICT-HOLDOUT-EVIDENCE-20261227-001.md)

| Criterion | Status | Evidence and remaining boundary |
|---|---|---|
| 1. Raw, per-chunk and block candidates | Covered for selection | A2.4d compares accelerated raw, single frames, 4 and 16 chunks and approximately 256 KiB and 1 MiB groups. Its container is CSCLAB03. [Fixed24 replay](../research/results/REPO-PACK-001-EVIDENCE-20261230-002.md#new-a24d-replay-and-the-binary-holdout) checks the selected single-frame path. |
| 2. Verify and deduplicate first | Covered | [PackIngest](../../src/ChunkShift.Repository/Packs/PackIngest.cs) checks the active or sealed owner before encoding a new entry. [Duplicate test](../../tests/ChunkShift.Repository.Tests/Packs/PackIngestTests.cs) accounts for compression attempts. Scope is the ingest session. |
| 3. Raw fallback | Covered | [Encoder](../../src/ChunkShift.Repository/Packs/PackEncoder.cs) and [policy](PACK-V1-CANDIDATE.md#7-implementation-profile-informative). [Exact savings controls](../../tests/ChunkShift.Repository.Tests/Packs/PackSavingsBoundaryTests.cs) pin rounding and the physical denominator. Level zero disables compression. Levels 1 and 3 are opt-in. The initial 500 basis points include the 60-byte entry cost. |
| 4. Fetch and decode amplification | Covered for the tested inputs | A2.4d reports per-key fetched and decoded bytes and partial-group rewrite costs. [Range model](../research/results/REPO-PACK-001-EVIDENCE-20261230-002.md#remote-range-model-for-148) counts application ranges, excluding transport. |
| 5. Dictionary identity and lifetime | Excluded from v1 | The holdout binds exact dictionary bytes by SHA-256 and models retention. Implicit dependencies are rejected. The decoder refuses even an explicit zero dictionary ID. Reopening requires dictionary reachability through repack and GC. |
| 6. Corruption and bounds | Covered | [Codec cases](../../tests/ChunkShift.Repository.Tests/Packs/PackCodecTests.cs), [window and entropy guard](../../src/ChunkShift.Repository/Packs/ZstdWindowGuard.cs). Truncation, invalid fields, excess output, invalid history and malformed tables fail closed. |
| 7. Exact length and logical identity | Covered | [Decoder](../../src/ChunkShift.Repository/Packs/PackDecoder.cs) and [verified access](../../src/ChunkShift.Repository/Packs/PackIndex.cs). Verify the stored CRC, frame envelope, bounded result length and full logical hash before exposing bytes. |
| 8. Bounded implementation | Covered | [Limits](../../src/ChunkShift.Repository/Packs/PackLayout.cs), [accounting](PACK-V1-CANDIDATE.md#71-accounting-and-complexity). Per-frame scratch, window, per-pack decoded work and aggregate work are distinct. |
| 9. Logical compatibility | Covered | [Core project](../../src/ChunkShift/ChunkShift.csproj) has no Repository codec dependency. [Independent replay](#independent-replay) includes unchanged CSM, CSP and FastCDC fixtures. |
| 10. Design consequence | Covered for the candidate | [Wire profile](PACK-V1-CANDIDATE.md#3-frame-contract) admits raw or one independent zstd frame. [Copy tests](../../tests/ChunkShift.Repository.Tests/Packs/PackRecoveryTests.cs) bind exact stored bytes to a trusted descriptor. [Integrated GC cost](../research/results/REPO-GC-001-EVIDENCE-20270101-001.md#integrated-small-fixture) separates prior verification, transfer and re-encoding. |

The dictionary study used **generated** version families, training on
v1–v3 and testing v4, v5 and v8. The trained dictionary choice remains
deferred. A real release family, measured cache hits and dictionary fetch
and retention costs remain necessary for a positive dictionary decision.
A2.4d includes real managed assemblies and synthetic controls. Do not
generalize that evidence to owner PAK, installer, VM/database and media
corpora. The decision's hosted hardware-CRC and level comparisons remain
open for promotion of runtime defaults. Keep the candidate's raw default.

## #144 · Fixed24 Pack v1

[Issue](https://github.com/definitely-stable/ChunkShift/issues/144) ·
[Wire candidate](PACK-V1-CANDIDATE.md) ·
[Historical acceptance audit](../research/results/REPO-PACK-001-EVIDENCE-20261230-002.md#acceptance-audit-for-144) ·
[Measurement protocol](../research/REPO-PACK-001-FIXED24-PROTOCOL.md)

| Criterion | Status | Evidence and remaining boundary |
|---|---|---|
| 1. Physical identities | Covered | [§1](PACK-V1-CANDIDATE.md#1-identities-and-scope), [verification](../../src/ChunkShift.Repository/Packs/PackVerification.cs). Opaque 32-byte PackId and external SHA-256 over every serialized byte have different roles. A self-consistent observed digest supplies no trust anchor. |
| 2. Homogeneous suite | Covered | [Suite rotation](../../tests/ChunkShift.Repository.Tests/Packs/PackIngestTests.cs#L132), [reader](../../src/ChunkShift.Repository/Packs/PackReader.cs). Global keys carry the suite. |
| 3. Layout and features | Covered | [§2](PACK-V1-CANDIDATE.md#2-canonical-serialization), [wire](../../src/ChunkShift.Repository/Packs/PackWire.cs), [vectors](../../tests/ChunkShift.Repository.Tests/Packs/PackVectorTests.cs). Unknown required bits fail. P0 and candidate magics are distinct. |
| 4. Tail discovery | Covered | [Range tests](../../tests/ChunkShift.Repository.Tests/Packs/PackRangeTests.cs). One logical 104-byte suffix. Header and index reads are separate. No payload at structural open. |
| 5. Independent decoding | Covered | #138 rows 6–8, [independent decoder](../../tools/repository-pack-lab/v1_pack_verifier.py). No previous frame or dictionary required. |
| 6. Independent orderings | Covered | [Writer](../../src/ChunkShift.Repository/Packs/PackWriter.cs), [lookup](../../src/ChunkShift.Repository/Packs/PackIndex.cs), [raw tests](../../tests/ChunkShift.Repository.Tests/Packs/PackRawTests.cs). Each physical ordinal has one strictly sorted full-key entry. |
| 7. Physical checksum | Covered for the wire | [CRC measurements](../research/results/REPO-PACK-001-EVIDENCE-20261230-002.md#physical-crc-decision), [backend checks](../../tests/ChunkShift.Repository.Tests/RawPackCrc32CAccelerationTests.cs). Preserve Castagnoli CRC32C over exact stored bytes. Keep acceleration policy separate. |
| 8. Exact recovery | Covered | [Pack recovery](../../tests/ChunkShift.Repository.Tests/Packs/PackRecoveryTests.cs), [external runs and exact multiset](../../tests/ChunkShift.Repository.Tests/Indexes/IndexRecoveryTests.cs#L35). Include alternate locations, suites, lengths, checksums, ordinal and encoding. |
| 9. Hostile parsing | Covered within tested bounds | [Range and allocation guards](../../tests/ChunkShift.Repository.Tests/Packs/PackRangeTests.cs#L100), [prior differential campaign](../research/results/data/REPO-PACK-001-20261230-002/verification.json). Recheck the reviewed head before freeze. |
| 10. Worst-case writer | Covered for configured bounds | [65,536-frame case](../../tests/ChunkShift.Repository.Tests/Packs/PackBudgetTests.cs#L11), [accounting](PACK-V1-CANDIDATE.md#71-accounting-and-complexity). Bound count, physical and index bytes independently. Dedicated legal oversize objects preserve logical chunks. |
| 11. Target-size evidence | Partial | [16/32/64/128 MiB geometry](../research/results/REPO-PACK-001-EVIDENCE-20261230-002.md#file-geometry-and-the-cost-of-opening-an-index), [projected ranges](../research/results/REPO-PACK-001-EVIDENCE-20261230-002.md#remote-range-model-for-148). Linux overlay measurements leave the requested representative NVMe comparison open. No target is a wire constant. |
| 12. Copy-through | Covered | [Verified transfer](../../tests/ChunkShift.Repository.Tests/Packs/PackRecoveryTests.cs#L13), [copy vs re-encode](../research/results/REPO-PACK-001-EVIDENCE-20261230-002.md#encoded-transfer-versus-decode-and-re-encode). Recheck the copied interval under the full verification receipt. Verify the fresh destination. |
| 13. Crash and failure | Covered for local process visibility | [Install faults](../../tests/ChunkShift.Repository.Tests/Packs/PackInstallTests.cs), [process replay](../../tools/repository-pack-lab/PACK-V1.md), [publication cuts](../../tests/ChunkShift.Repository.Tests/Catalogs/PublicationFailureTests.cs). Complete unreachable objects can remain. No power-loss guarantee. |
| 14. Stable Core and CSM | Covered | [Compatibility](PACK-V1-CANDIDATE.md#6-example-and-compatibility) and [fixture checks](#independent-replay). No Core storage API or new persisted logical identifier. |

The [pre-freeze comparison](../research/results/REPO-PACK-001-PREFREEZE-EVIDENCE-20261227-001.md)
tested checkpoint and variable-length alternatives. Its `PrefixSumCompact24`
is a different representation from Fixed24 with explicit UInt64 physical
offsets. The [full-key controls](../research/results/REPO-PACK-001-EVIDENCE-20261230-002.md#full-key-lookup-alternatives-for-145)
compare direct and two-level layouts. These results do not qualify a
compressed offset implementation on ARM64. Further integer compression
requires its own bounded-access, corruption and platform evidence.

## #10 · Foundation exit

[Issue](https://github.com/definitely-stable/ChunkShift/issues/10) ·
[Execution roadmap](REPOSITORY-EXECUTION-ROADMAP-20261125.md)

| Criterion | Status | Evidence and remaining boundary |
|---|---|---|
| 1. #133 in pack ingest | Covered for the prototype | [#133](#133--logical-ingest) includes independent writers, mixed overlap and recovery. Performance remains subject to #133 row 9. |
| 2. Implemented, independently decoded and fuzzed candidate | Covered for candidate | [Decoder and replay commands](../../tools/repository-pack-lab/PACK-V1.md), [retained campaign](../research/results/data/REPO-PACK-001-20261230-002/verification.json). Fresh platform qualification is separate. |
| 3. PackId / PackDigest | Covered | #144 row 1 and [descriptor checks](../../tests/ChunkShift.Repository.Tests/Packs/PackVectorTests.cs). |
| 4. Self-indexed pack truth | Covered | [PackRebuilder](../../src/ChunkShift.Repository/Packs/PackRebuilder.cs) accepts an explicit set of pack paths. Root, manifest and ref membership cannot be inferred by listing files. |
| 5. Bounded writer and readers | Covered under limits | #144 rows 9–10 and [memory and count record](../research/results/REPO-PACK-001-EVIDENCE-20261230-004.md). A million locations in the flat rebuild reached 344.11 MiB process peak. Never interpret a metadata budget as a process limit. |
| 6. No unchecked output | Covered | #138 row 7 and #144 rows 4–5, 9. Discovery and open grant no payload or copy trust. |
| 7. #138 integrated | Covered for the candidate | [Encoding decision](../research/results/REPO-COMP-138-DECISION-20261227-001.md), [implementation](../../src/ChunkShift.Repository/Packs/PackEncoder.cs). Retain separate production gates. |
| 8. #146 integrated | Covered for capability | [Scorecard](../research/results/REPO-LOC-001-EVIDENCE-20261227-001.md), [placement policy](REPOSITORY-LOCALITY-146.md), [multiversion restores](../../tests/ChunkShift.Repository.Tests/Placement/MultiversionRestoreTests.cs). Preserve sparse alternatives and direct A. No automatic duplication. |
| 9. Policy target and matrix | Partial | #144 row 11. The matrix and explicit range model exist. Representative device qualification is outstanding. |
| 10. Destructive derived-index recovery | Covered | [Delete the derived directory](../../tests/ChunkShift.Repository.Tests/Catalogs/PublicationTests.cs#L161), [compare exact physical rows and recover a lost segment](../../tests/ChunkShift.Repository.Tests/Indexes/IndexRecoveryTests.cs#L35). Use the same retained membership. |
| 11. Internal boundary | Covered | #133 row 8. No public Repository provider contract is frozen. |
| 12. Core and CSM compatibility | Covered | #138 row 9 and #144 row 14. |

## Independent replay

The review used Python 3.14.10 with libzstd 1.5.7 on Linux x64. These
are checks of retained evidence and existing fixtures. No new performance
samples were collected.

1. The [oracle instructions](../../tools/repository-pack-lab/PACK-V1.md)
   reproduced the 44 vector bytes and verdicts (11 accepted, 33 rejected).
   The separate 21 supplied examples matched their recorded SHA-256,
   fields and verdicts (7 accepted, 14 rejected). They are optional
   external inputs. The Pack v1, P0 and benchmark-audit Python test files
   passed 24, 8 and 8 tests respectively. BLAKE3 passed 37 vectors, CSM 62,
   CSP 125 and FastCDC 48 fixture/preset digests.
2. Following the [002 audit](../research/results/data/REPO-PACK-001-20261230-002/README.md#recheck-retained-observations)
   reproduced both Linux x64 summaries at `0693cb2`. Each engine covered
   232 controls, 64 paths and 162 replays. The [common projection](../research/results/data/REPO-PACK-001-20261230-002/common.json)
   agreed byte for byte, including 520,704 individual probes. JIT and
   NativeAOT timings stay separate.
3. [003](../research/results/REPO-PACK-001-EVIDENCE-20261230-003.md) definition
   hashes and the short rebuild summary reproduced. All four dense pairs
   favored the bounded read grouping in each suite. This addresses the
   local density regression at the sampled revision. For [004](../research/results/REPO-PACK-001-EVIDENCE-20261230-004.md)
   all 12 recorded observations matched the retained oracle projections
   with 60 index bytes per location, both limit guards rejected and all
   raw-only file sizes equaled `168P + 60N + decoded bytes`.
4. The present pack sources differ from the 002 timing revision in
   `PackIndex.cs`, `PackRebuilder.cs` and `PackVerification.cs`. The
   004 source list also predates changes to `Program.cs` and `V1Scale.cs`.
   The earlier results belong to their recorded revisions.

To repeat the targeted checks from the repository root, use the linked
002 instructions in addition to the following commands.

```bash
lab=tools/repository-pack-lab
python3.14 -B "$lab/v1_vectors.py" --verify
for test in test_v1_pack_verifier.py test_p0_pack_verifier.py
do
  python3.14 -B -m unittest discover -s "$lab" -p "$test"
done
python3.14 -B -m unittest discover -s tools/repository-pack-v1-bench -p test_audit.py
python3.14 -B tools/csm-fixtures/blake3_reference.py
python3.14 -B tools/csm-fixtures/generate.py --verify tests/ChunkShift.Tests/Fixtures/CsmV1
python3.14 -B tools/csp-fixtures/generate.py --verify tests/ChunkShift.Patching.Tests/Fixtures/CspV1
python3.14 -B tools/reference/fastcdc_reference.py --verify
(cd docs/research/results/data/REPO-PACK-001-20261230-003 &&
  sha256sum --check definition.sha256 && python3.14 -B summarize.py)
PYTHONPATH="$lab" python3.14 -B - <<'PY'
import json
from pathlib import Path
from v1_scale import audit
p = Path("docs/research/results/data/REPO-PACK-001-20261230-004/results.json")
data = json.loads(p.read_bytes())
audit(data)
for sample in data["samples"]:
    row = sample["observed"]
    if not row["zstdFrames"]:
        overhead = 168 * row["packs"] + 60 * row["locations"]
        assert row["physicalBytes"] == overhead + row["decodedBytes"]
PY
```

## Remaining decisions

- **Ingest qualification.** Repeat the local CPU and contention protocols
  on representative large roots. Measure joint high-water marks during
  rebase and sorting and separate allocated blocks from logical lengths.
- **Hosted checks.** Run the existing
  [JIT/NativeAOT probe and differential smoke](../../.github/workflows/repository-native-aot.yml),
  solution CI, heavy validation and CodeQL against the reviewed revision.
  CI coverage and retained benchmark qualification answer different questions.
- **Longer qualification.** The [manual Pack workflow](../../.github/workflows/repository-pack-v1.yml)
  defines a 65,536-case campaign and six full Linux x64, Linux ARM64 and
  Windows x64 JIT/NativeAOT lanes. Retain the run IDs, source and corpus
  locks, cross-engine maps, rejected cases and performance disposition for
  the reviewed revision. Repeat the size, lookup, restore, verification
  and copy measurements on known representative NVMe and owner corpora.
  Keep projected Range costs labeled separately.
- **Runtime policy.** Repeat A2.4d on the target platforms. Report actual
  stored bytes, raw-fallback rate, encoder and decoder CPU, setup calls,
  memory, single-read amplification, sequential restore and verified
  transfer cost by workload and suite. Keep generated and owner-provided
  data separate.
- **Separate decisions.** Keep production codec and acceleration defaults,
  physical placement policy and power-loss authority independent of the
  byte-layout decision. The remaining coverage does not justify a freeze.
