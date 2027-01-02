# Repository generation qualification

**2027-01-02 · [#11](https://github.com/definitely-stable/ChunkShift/issues/11) · ADOPT the internal local metadata layer. DEFER production qualification.**

Review of `8e1f72f14f6ef247dc38e28d35903000aeb65075`. The admission
allocation and memory-backed read studies below are follow-ups. Each
measurement belongs to its recorded revision. All twelve exit criteria
have coverage within the metadata scope of
[RFC-0001 §12](RFC-0001-target-architecture-2026.md#12-repository-architecture)
and the [scale gate](REPOSITORY-R0-PREFLIGHT-20261124.md#pre-registered-experimental-gates).
[#10](REPOSITORY-PACK-QUALIFICATION-10.md) remains the upstream pack
dependency. Direct A, Fixed24 and logical identities are unchanged.
Pack format freeze, provider durability and public APIs require separate decisions.

## Acceptance

| # | Criterion | Implementation and evidence |
|---:|---|---|
| 1 | GlobalIndex v1 | [#145](REPOSITORY-GLOBAL-INDEX-QUALIFICATION-145.md) qualifies suite-homogeneous direct columns, bounded overlapping L0 and disjoint ranges per stable level. |
| 2 | PackOrdinal | [GIX](GLOBAL-INDEX-V1-CANDIDATE.md#segment) stores u32 ordinals into 76-byte local descriptors. Count repeated descriptors in every segment. |
| 3 | Bounded immutable index | [Limits](../../src/ChunkShift.Repository/Indexes/IndexLimits.cs) default to 64 MiB per segment, 256 MiB per view, 65,536 slots, 262,144 packs and 1.5B locations. Concurrent views and scratch need separate reservations. |
| 4 | Exact point and batch | [Read view](../../src/ChunkShift.Repository/Catalogs/RepositoryReadView.cs#L58-L82) binds hits to retained descriptors. [Multilayer tests](../../tests/ChunkShift.Repository.Tests/Indexes/MultilayerBatchTests.cs) check sorted distinct `(HashSuiteId, ChunkId)` queries, positions and copies. Discard streamed output on failure. |
| 5 | Generation and CAS | [Stage](../../src/ChunkShift.Repository/Catalogs/RepositoryStore.cs#L244-L345) packs, GIX/GIC, manifests, root and generation. [Admit and swap](../../src/ChunkShift.Repository/Catalogs/PublicationFiles.cs#L173-L240) replaces the 128-byte named ref last under a per-ref lock, syncs and reads back. |
| 6 | Stale writers | [Update](../../src/ChunkShift.Repository/Catalogs/RepositoryStore.cs#L185-L242) checks ancestry and rebases remaining additions on the winner. Failure to prove ancestry or exhaustion of retries yields a conflict. [Races](../../tests/ChunkShift.Repository.Tests/Catalogs/PublicationFailureTests.cs#L144-L249) include maintenance. |
| 7 | Sparse alternatives | [#146](REPOSITORY-LOCALITY-146.md) keeps strict ordinary ingest. Each additional location costs 34 bytes plus any new descriptor. [Multiple versions](../../tests/ChunkShift.Repository.Tests/Placement/MultiversionRestoreTests.cs) exercise restore. |
| 8 | Metadata compaction | [Merge](../../src/ChunkShift.Repository/Indexes/IndexRebuilder.cs#L239) preserves unrelated ranges and root membership. The [64k case](../research/results/REPO-INDEX-006-EVIDENCE-20261231-001.md#rebuild-and-admission) read 4,007,680 and wrote 3,867,392 GIX bytes with zero payload opens. |
| 9 | Recovery | [Rebuild](../../src/ChunkShift.Repository/Indexes/IndexRebuilder.cs#L13-L72) verifies retained packs and externally sorts self-index entries into a fresh namespace. [Four generations](../research/results/REPO-PUBLISH-004-EVIDENCE-20270101-001.md) include complete derived-directory loss and byte comparison. |
| 10 | Verification cache | [#139](REPOSITORY-READER-VERIFICATION-20270101.md) binds reuse to a pinned generation, PackId, PackDigest, descriptor and verified handle. [Session tests](../../tests/ChunkShift.Repository.Tests/Verification/CatalogPackSessionTests.cs) cover replacement and invalidation. |
| 11 | Physical stress and 1B budgets | The [scale evidence](#scale-evidence) covers physical index files with synthetic keys. Larger end-to-end trials remain open. |
| 12 | Authority | The [selected root](REPOSITORY-GENERATIONS-CANDIDATE.md#one-visible-state) identifies retained packs and manifests. A DB, orphan, standalone index head or directory scan cannot reconstruct missing membership or select the latest generation. |

## Publication failures and collection

The [independent process probe](../../tools/repository-pack-lab/v1_repository_process.py#L155-L210)
checks the previous pin, restart and conditional retry across 13 publication
exits plus a manifest cut. It covers packs before GIX, GIX before generation,
generation before ref, swap conflict, immediate post-swap exit, three
compaction cuts and a concurrent pinned reader.
[Staged candidate tests](../../tests/ChunkShift.Repository.Tests/Catalogs/PublicationFailureTests.cs#L94-L129)
reject missing or corrupt segments before visibility changes. After an
ambiguous swap, [reconcile](../../src/ChunkShift.Repository/Catalogs/RepositoryStore.cs#L97-L117)
against named history. Historical acceptance alone cannot establish
continued readability.

The [original local probe](REPOSITORY-GENERATIONS-CANDIDATE.md#reproduction-and-review)
ran on Linux x64. The [hosted restart check](https://github.com/definitely-stable/ChunkShift/pull/693)
used the merge checkout `956e4ada5256dd103ee417516367b493ddd84359`.
Its tree matched both the PR head `f0595e3` and the accepted `b49a65e`.
It exercised the small fixture
on [Windows x64](https://github.com/definitely-stable/ChunkShift/actions/runs/53228925418/job/164837082836),
[Linux x64](https://github.com/definitely-stable/ChunkShift/actions/runs/53228925418/job/164837083111)
and [Linux ARM64](https://github.com/definitely-stable/ChunkShift/actions/runs/53228925418/job/164837083145).
All three reports matched the local JSON, including generation, root,
catalog and manifest IDs, 14 publication and three compaction exits,
one race winner, one successful rebase, all three derived-object recoveries
and rejection of pack loss. SHA-256 of each indented UTF-8 report with
LF line endings and a single final LF was
`84d8f23cb861305e829a5794567e0c748a7a3e228fc66ddaa57cc512234ac0d4`.
Each job also passed 1,295 Repository tests on each of .NET 10 and 11.
Optional larger inputs and eight-way contention were separate Linux trials.

[Bounded schedules](../research/results/REPO-VERIFY-001-EVIDENCE-20270101-003.md)
and the [hosted replay](../research/results/REPO-VERIFY-001-EVIDENCE-20270101-004.md)
supplement process tests. Cooperative writers, a stable private directory,
atomic replacement and working barriers are prerequisites. Power loss
and hostile rollback remain outside this evidence.

[#12](REPOSITORY-COLLECTION-147.md#rewrite-publish-retire) owns payload
repack and deletion. Repack rechecks all protected heads and rejects a
stale plan. [Sweep](../../src/ChunkShift.Repository/Catalogs/Retirement.cs#L124)
requires retained-history checks, a fresh grace period after restart or
head change and exclusion of managed readers. A generation swap grants
no unlink authority. The [100M-row join](../research/results/REPO-GC-003-EVIDENCE-20270101-001.md)
uses two locations per key and synthetic payloads. It performs no deletion.

## Scale evidence

[1M–100M](../research/results/REPO-INDEX-006-EVIDENCE-20261231-001.md#physical-metadata-scaling)
used complete physical inventories and cumulative peak RSS. The separate
[1B worker](../research/results/REPO-INDEX-007-EVIDENCE-20270101-001.md)
authenticated 2,000 files sequentially, with 10,000 hits and 6,000 misses.
It kept three sample images for independent decoding. Its incomplete
directory cannot be published.

| Keys | GIX files | PackTable rows | Table bytes within GIX | GIX + GIC bytes | Worker peak MiB |
|---:|---:|---:|---:|---:|---:|
| 1M | 2 | 250 | 19,000 | 62,019,512 | 327.04 |
| 10M | 20 | 2,500 | 190,000 | 620,194,256 | 593.48 |
| 100M | 200 | 25,000 | 1,900,000 | 6,201,941,696 | 593.48 |
| 1B | 2,000 | 250,000 | 19,000,000 | 62,019,416,096 | 195.96 |

These local placements use 125 packs per range and about 62.02 B/key.
[Study limits](../../tools/repository-pack-lab/V1-SEGMENTS.md#decision-rule)
were 64 B per primary, 72 B/key with tables, 64 MiB live images and
1 GiB worker RSS. At 1M, 10% extra copies raised storage to 65.42 B/key.
At 250,000 packs **per range**, [one 500k-key GIX](../research/results/REPO-INDEX-006-EVIDENCE-20261231-001.md#sparse-locations-and-1b-arithmetic)
used 50,000,096 B and [opened](../../tools/repository-pack-lab/V1SegmentScale.cs#L147-L149)
in 221.11 ms. Its 1B projection exceeds the target at 100,000,416,096 B.
Separately, a [root](../../src/ChunkShift.Repository/Catalogs/RepositoryRoot.cs#L40-L46)
for 250,000 distinct packs would add 20,000,096 B plus 76 B per manifest,
then 192 B per generation and 128 B per ref.

At 100M, catalog open took 0.238 ms, first point 34.28 ms and warm
p50/p95 1.413/14.862 µs. Local 1k/10k/1M batches took 101.60/81.86/293.14 ms.
A distributed 1k batch opened all 200 images in 10.18 s. The query phase incurred
537,628 minor and zero major faults. Private buffered reads leave OS
cache state uncontrolled. Device-cold and mmap behavior remain open.
The [tmpfs follow-up](../research/results/REPO-INDEX-002-EVIDENCE-20270102-001.md)
rechecked 200 versus 6,000 GIX files at 100M. For 1k queries, 1 MiB targets
reduced GIX traffic from 6.17 GB to 0.96 GB while increasing opens from
199 to 920. Keep the existing default.

## Physical packs and next checks

* [Standalone rebuild](../research/results/REPO-INDEX-006-EVIDENCE-20261231-001.md#rebuild-and-admission)
  verified 1M frames from 1,024 packs at 152,924 frames/s. The separate
  [1M lifecycle](../research/results/REPO-PUBLISH-005-EVIDENCE-20270101-001.md)
  covered G1–G5, rebase, compaction, index loss and rebuild. G5 used 89
  descriptors (6,764 B) for 22 packs. [Independent replay](../research/results/REPO-PUBLISH-005-EVIDENCE-20270101-002.md)
  checked all generations and the extra copy of zero.
* [Small appends](../research/results/REPO-PUBLISH-002-EVIDENCE-20270101-001.md)
  reached 2.2M starting locations. Even [inherited coverage](REPOSITORY-GENERATIONS-CANDIDATE.md#admission-of-small-additions)
  reauthenticates every active image. The [map boundary](../research/results/REPO-PUBLISH-007-EVIDENCE-20270101-001.md)
  used a separate 2,097,153-key G1. The [allocation follow-up](../research/results/REPO-PUBLISH-008-EVIDENCE-20270101-001.md)
  saved 45.1% at that boundary. Timing and peak RSS gains remain unproven.
* [10M preparation](../research/results/REPO-PUBLISH-005-EVIDENCE-20270101-003.md)
  verified 202 packs, 640,034,000 B and 10,000,001 frames. **No G1 was published.**
  Preserve the two paging rejections and the first attempt's accounting
  limitation. Short checks can replay the ledger, [small histories](../../tools/repository-pack-lab/physical_smoke.py)
  and failure probes. They cannot qualify a partial publication.
* Require complete 10M G1–G5 and independent replay before starting
  100M physical frames. Use the [corrected allowances](../../tools/repository-pack-lab/V1-PHYSICAL.md#budgets-and-interpretation)
  and [reservation floors](../research/results/data/REPO-PUBLISH-006-20270101-001/PLAN-10M-100M.md)
  of 3.1 + 1.25 GB and 30 + 11 GB respectively for repository and scratch.
  G5 alone allows up to 322,392 and 30,582,552 B for repeated PackTables.
  G3/G4 can require 22 and 202 slots, one more than the respective G5
  bounds. The 10M G1 estimate alone is 382.7 CPU seconds. Both scales need
  measured high-water marks and complete recovery evidence.
