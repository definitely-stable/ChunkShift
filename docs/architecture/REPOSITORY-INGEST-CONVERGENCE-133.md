# Ordinary ingest and catalog convergence

Refs #133, #10, #11 and #146. This is an internal local prototype under
[RFC-0001 §12](RFC-0001-target-architecture-2026.md#12-repository-architecture).
[Pack v1 Fixed24](PACK-V1-CANDIDATE.md), [GlobalIndex A](GLOBAL-INDEX-V1-CANDIDATE.md),
CSM and the [generation format](REPOSITORY-GENERATIONS-CANDIDATE.md) are unchanged.

## Two publication intents

* `RepositoryStore.PublishIngestAsync` takes a completed `PackIngestResult`
  and optional CSM paths. An ordinary writer contributes missing logical
  objects to one named ref. Repeating an already admitted set, including
  its manifests, leaves the ref unchanged.
* `RepositoryStore.PublishAsync` still requests specific physical placements.
  It can deliberately retain alternate PackIds. Ordinary ingest leaves
  these in place. A storage policy must request any collapse explicitly.

[Managed ingest](REPOSITORY-MANAGED-INGEST-133.md) offers the first intent
through a producer callback that also records positively installed packs.
Choose it before staging if offline orphan reconciliation is required.

The caller controls a stable private directory. In a managed repository,
when supplying an already completed batch hold `BeginWriter(name)` from
before staging through publication. The publication transaction also holds its own retention pin. The operation
uses the original expected descriptors from the completed finite batch.
Caller-reported paths, locations and counters confer no authority. The
returned source locations describe the original packs. Use the resulting
generation for all subsequent reads.

## From input to visibility

1. [PackIngest](../../src/ChunkShift.Repository/Packs/PackIngest.cs) validates
   scanner lengths and order or accepts an explicit logical object. It checks
   the complete uncompressed bytes against `(HashSuiteId, ChunkId)`, enforces
   the operation quotas, deduplicates within the batch and verifies private
   files before immutable installation. The public ref still points at the
   prior generation.
2. [The ingest planner](../../src/ChunkShift.Repository/Catalogs/IngestPublication.cs)
   snapshots the descriptors, checks aggregate quotas and reopens the exact
   basis of the attempted update. A full scrub compares every retained
   physical frame with the index projection and verifies manifests. This
   establishes both presence and absence. A structurally valid index could
   otherwise relabel a row and hide a duplicate.
3. Reopen every original input by PackId. Require its expected PackDigest,
   frame checksums, lengths and logical hashes, even for full overlap.
   Reject a repeated logical key across inputs from the same batch. Ask
   `BatchLocate` for sorted windows of at most 1,024 keys. For each match,
   recheck one retained descriptor and its frame and compare decoded length
   and exact bytes from both sources.
4. Keep a wholly new pack unchanged. Exclude an entirely redundant pack
   from the addition. For a mixed pack, copy the missing representations
   in physical order into a fresh PackId. Check each copy against its
   verified stored-byte binding and check the new pack's length, seal and
   no-replace installation. For `m` omitted frames, the new pack is
   `60m + sum(omitted stored lengths)` bytes smaller.
5. [Generation publication](../../src/ChunkShift.Repository/Catalogs/RepositoryStore.cs)
   stages the selected additions and the complete CSM set independently.
   Reused owners are physical dependencies even without a new manifest.
   Final admission checks their digests again, including for a no-op.
   Only conditional replacement of the named ref publishes new state.

If the current generation changes, the existing bounded CAS loop checks
ancestry and **restarts from the original descriptors**. It rechecks the
new basis and the input. The sealed manifest identities remain independent of filtering.
The ordinary generation writer may reuse an index delta for an identical
surviving pack set in the same index namespace. A changed basis never inherits
the previous decision to omit a frame.

| Situation | First selection | Selection after losing the swap |
|---|---|---|
| Input `base, common, outside`. The basis has `base`. A winner adds `common`. | Copy `common, outside` | Copy `outside`. Retain the winning copies of both other keys and all manifests. |
| Input `old, new`. A manifest-only collection drops `old`. | Copy `new` | Keep the entire original input. The first attempt's omission would lose `old`. |
| All inputs identical, different PackIds | Each writer stages a pack | The winner supplies every key. Losers verify and reuse it. |

Temporary files owned by an ordinary failed rewrite are cleaned up.
A crash or losing attempt can leave complete unreferenced packs, segments
and generations. A directory listing cannot admit them. No orphan sweeper
is implied. A response lost after replacement requires `Reconcile` against
the named history. The [local generation guarantees](REPOSITORY-GENERATIONS-CANDIDATE.md)
apply, including file flushes and directory barriers on supported platforms.
Process-visible atomicity and recovery from injected failures do not establish
power-loss durability on a storage device.

## Limits and costs

The operation reuses `PackSetLimits` (default 1,024 input packs, 1,000,000
unique frames, 128 MiB of serialized indexes, 16 GiB physical, 32 GiB
decoded), the local repository limits and each pack's own ceilings.
They apply before duplicate elimination. Pass matching finite limits when
staging larger sessions. A multi-pack input needs a key set bounded by
the input frame count. A single pack already has strictly distinct keys.
Each match window holds at most 1,024 owners and one retained reader.
Selection keeps one boolean per incoming frame in a pack, the verified
copy bindings for that pack and frame-sized comparison buffers. The writer
requires enough metadata for copy preparation and each compared frame must
fit `MaxMaterializedBytes`. These per-component limits are separate from
process RSS.

The conservative proof reads the **whole active snapshot** once per new
basis and externally sorts its projection under the index run and temporary
space budgets. It can revisit winner packs in different windows. No ancestor
payloads or unbounded historical key set are accumulated. The existing
history and attempt limits bound lineage traversal and retries. Every losing
mixed rewrite can install up to one additional partial pack per original
source. That disk cost survives the attempt. Small changes to very large
repositories need a separately qualified incremental proof before making
latency claims.

[Tests](../../tests/ChunkShift.Repository.Tests/Catalogs/IngestPublicationTests.cs)
cover independent writers, mixed overlap, concurrent collection, duplicate
corruption, misleading rehashed indexes, cancellation, lost acknowledgements
and rebuild. [REPO-INGEST-004](../../tools/repository-pack-lab/V1-INGEST.md)
specifies the short contention and amplification screen.
