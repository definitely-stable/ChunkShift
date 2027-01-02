# Repository engineering checkpoint · 2027-01-02

This checkpoint covers the internal implementation through
[verified progress](https://github.com/definitely-stable/ChunkShift/commit/617e1a4).
The [previous checkpoint](ENGINEERING-CHECKPOINT-20270101.md) covers
Core and Patching. [RFC-0001 §12](RFC-0001-target-architecture-2026.md#12-repository-architecture),
[the plan](../../PLAN.md#13-later-tracks) and the [roadmap](../../ROADMAP.md)
govern the milestones. Each [experiment](../research/EXPERIMENT-INDEX.md)
retains its own input, revision and limits.

**Keep direct A, Fixed24 and Raw by default.** The current repository
can ingest, publish, find, restore, repack and retire data on a cooperative
local store. A remote publisher can conditionally install a ref on the
tested origins under a retain-all contract. Pack freeze, deployment
approval and the public Repository API remain separate decisions.

## What is accepted

| Scope | Internal decision | Limit |
|---|---|---|
| M5 · [#10, #138 and #144](REPOSITORY-PACK-QUALIFICATION-10.md) | Retain the self-indexed [pack candidate](PACK-V1-CANDIDATE.md), independent frames and opt-in per-chunk compression after deduplication. | Keep the three issues open for qualification. The comparison of historical readers and the Fixed24 accounting study answer different questions. |
| M5 · [#133](REPOSITORY-INGEST-CONVERGENCE-133.md) | Concurrent ordinary ingests converge on one visible owner per key. [Managed recovery](REPOSITORY-MANAGED-INGEST-133.md) can return unadopted objects with proof of installation. | Explicit alternate placement is separate. Retain ambiguous installations for reconciliation. |
| M5 · [#145](REPOSITORY-GLOBAL-INDEX-QUALIFICATION-145.md) and [#11](REPOSITORY-GENERATION-QUALIFICATION-11.md) | Accept the exact segmented index and the local generation protocol within their measured budgets. Readers pin one generation. A stale writer must rebase. | #11 depends on #10. Rebuilding an index requires trusted membership. An object listing cannot select the last committed generation. |
| M5 · [#139](REPOSITORY-READER-VERIFICATION-20270101.md) and [#146](REPOSITORY-LOCALITY-146.md) | Reuse proof only within its identity and stability contract. Keep sparse alternate locations and deterministic selection. | A frame read, cache hit or transport validator alone cannot authorize a whole pack. |
| M6 · [#12 and #147](REPOSITORY-COLLECTION-147.md) | Accept cooperative local retention, exact preview, copy-through repack and fenced reclamation. | No remote reclamation. Local process exits and a [bounded retention model](../research/results/REPO-VERIFY-001-EVIDENCE-20270101-004.md) cannot certify device durability. |
| M7 · [#134](CSM-LOGICAL-RANGES-134.md) and [#148](REPOSITORY-RECONSTRUCTION-QUALIFICATION-148.md) | Resolve ordered occurrences, deduplicate fetches, verify inputs and restore under explicit caps. | A stream may expose a verified prefix. New files remain private until successful installation. |
| M7 · [#13](REPOSITORY-DISTRIBUTION-QUALIFICATION-13.md) | Accept the local service results for static HTTP, a caching proxy, S3-compatible storage and the R2 emulator. | Keep deployment open. Live endpoints need their own range, retention, conditional write and cost evidence. |

## Scale of the evidence

Read each row independently. Combining the largest fixtures from
different experiments would overstate the size of the tested repository.

| Fixture | What actually ran | What remains |
|---|---|---|
| [Physical publication](../research/results/REPO-PUBLISH-005-EVIDENCE-20270101-002.md) | Independent G1–G5 replay at 1M distinct four-byte payloads plus one alternate location, including compaction and loss of derived indexes. | Larger physical histories and representative payload sizes. |
| [10M pack preparation](../research/results/REPO-PUBLISH-005-EVIDENCE-20270101-003.md) | 202 verified packs, 10,000,001 frames and 640,034,000 bytes. Two rejected paging attempts were retained. | First publication, later generations and independent recovery at 10M, then 100M. |
| [Sparse batches over 100M keys](../research/results/REPO-INDEX-002-EVIDENCE-20270102-001.md) | Direct A over 200 and 6,000 verified segment files on a memory-backed filesystem. Narrower segments reduced overall traffic in both mixed batches. Bytes from files opened solely for misses rose in the 1,000-key batch. | Target-device latency, including cold opens and the cost of more files. |
| [100M manifest](../research/results/CSM-RANGE-001-EVIDENCE-20270101-001.md) and [100M collection](../research/results/REPO-GC-003-EVIDENCE-20270101-001.md) | Real CSM range resolution and a separate exact metadata liveness join. | End-to-end payload publication, restore and actual retirement at this scale. |
| [1B index](../research/results/REPO-INDEX-007-EVIDENCE-20270101-001.md) | Sequential creation and authentication of 2,000 temporary segment files, 62,019,416,096 cumulative bytes with the catalog. | A simultaneously resident complete repository, physical payloads and high fan-out placement. Repeated PackTables can exceed 72 B/key. |

## Decision order

1. **Qualify the pack candidate.** Use the [full procedure](REPOSITORY-PACK-QUALIFICATION-10.md#pack-v1-qualification-before-freeze)
   on a reviewed source revision. Preserve failures, independent decoder
   results and the six engine and platform captures. Check the target
   size policy on representative owner inputs and known local NVMe.
   Resolve #144, #138 and #10 together before declaring a stable format.
2. **Finish the physical histories.** Reserve the
   [documented capacity](REPOSITORY-GENERATION-QUALIFICATION-11.md#physical-packs-and-next-checks).
   Complete each generation with bounded work and an independent replay.
   Preserve attempts that hit resource limits. Recheck authority after
   stale publication, compaction, index loss and recovery.
3. **Qualify each deployment separately.** Start with the
   [service checklist](REPOSITORY-DISTRIBUTION-QUALIFICATION-13.md#failure-coverage-and-decision-to-enable-writes).
   Measure discarded responses, retries, metadata and old-reader lifetime.
   Conditional updates alone do not make deletion safe.
4. **Review the release boundary.** Revisit the [R0 requirements](REPOSITORY-R0-PREFLIGHT-20261124.md)
   for the exact target filesystem, failure model and supported platforms.
   Document authority, compatibility and migration decisions before
   proposing a public surface or a release.
