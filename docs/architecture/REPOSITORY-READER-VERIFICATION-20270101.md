# Reader-scoped physical verification

Internal prototype for [#139](https://github.com/definitely-stable/ChunkShift/issues/139),
2027-01-01. Implements the verification boundaries of
[RFC-0001](RFC-0001-target-architecture-2026.md) §§12–14. No persisted
field, public API, trust root or default restore behavior changes.

## Contract

Every successful read returns caller-owned bytes whose exact length and
HashSuite digest match the requested `ChunkObjectKey`. The three decisions
below have different evidence and lifetimes.

1. **Eligibility** belongs to the accepted snapshot. On P0 the caller supplies
   a trusted generation identity and expected descriptor for one pack.
   This is a prerequisite, never a generation admission algorithm. On the
   [#645 generation stack](https://github.com/definitely-stable/ChunkShift/pull/645)
   use `VerifiedRepositorySnapshot` to resolve the named ref once for
   the operation. A generation object left by an interrupted publication
   cannot select itself. The snapshot pins the normalized directory,
   policy and validated head. Open local sessions and range readers from
   this same snapshot even if a concurrent writer appends, compacts or
   rebuilds. Lower-level head overloads require an already accepted head.
   Open every pack with that head. Validate the generation id and sequence, immutable
   root and catalog, then resolve the key through direct A on **every**
   request. Require the exact retained descriptor and compare its full
   location with the verified physical index. A pack that is still present
   on disk can be ineligible. A hit grants no authority to publish, retain,
   repair, delete or select another copy.
2. **Physical verification** covers the complete opened object. Apply the
   existing parser's size, extent, table, ordering, feature and checksum
   checks. Verify all frame CRCs, decoded lengths and logical digests while
   computing SHA-256 over the actual physical bytes. Require all expected
   descriptor fields including `PackId` and `PackDigest`. The former names
   a location, the latter binds the bytes. A new handle always starts with
   no cached frames even after this scan.
3. **Frame verification** applies to the actual bytes about to be returned.
   On a miss, the reader takes a fresh private copy, checks the checksum
   and verifies the logical key. Raw storage is the logical representation.
   For Zstd the reader first checks the SHA-256 of the stored bytes against
   the binding made during the successful physical scan. The existing
   restricted decoder verifies the exact decoded bytes against the logical
   key. This also applies after eviction. Fixed24 accepts raw and single
   chunk Zstd without an external dictionary. Unsupported flags, encodings
   and dictionaries cannot be admitted. A future dictionary-bearing format
   would require a pinned strong dictionary identity and new qualification.

The effective proof key comprises the owning reader, accepted generation,
optional scoped provider version, PackId, PackDigest, frame ordinal, offset,
stored length, stored CRC32C, encoding, suite-qualified ChunkId and raw
length. Invariant fields live on the session or in its immutable descriptor.
An ordinal locates a candidate in a private dictionary. The frame metadata
and **all freshly read stored bytes** must also match. Neither membership
nor a fast checksum can authorize reuse.

## Hit and ownership proof

An admitted raw entry owns a private clone. Each hit returns the newly read
array after exact equality. An admitted compressed entry owns the stored
array and a private copy of the validated decoded output. Each hit returns
another copy of that output after exact stored equality. No callback,
caller, shared array pool, separate reader or later generation can modify
the witnesses. Equality plus the original logical verification establishes
the invariant without another application-level digest or decode. This
saves computation, never the frame read. It assumes process and memory
integrity, trusted expected identities and the hash suites' usual guarantees.

## Ordered and mixed restores

For one verified pack, `RestoreWindowAsync` accepts up to 256 whole-frame
requests and an exact destination of at most 8 MiB. Split larger restores
at frame boundaries. Each physical and logical frame must fit the window.
Use the point API within its own materialization limits for larger frames.
Freeze the input. On the catalog stack resolve the sorted distinct keys in
one direct `BatchLocate`, checking membership and exact verified location.
Validate all logical lengths and the complete output extent before I/O.

Keep a target offset per occurrence. When necessary, sort by physical
ordinal. Combine adjacent extents into reads up to 256 KiB. Even adjacent
repeats issue separate reads of the same physical extent.
A hit checks the complete freshly read representation. On a miss admit
only when the next sorted occurrence has the same ordinal. This avoids
storing every cold singleton and permits one entry to cover distant repeats
in logical order. Return each verified occurrence to its original target.
On failure discard the window, which can contain noncontiguous verified
output. The lease is revoked.

Point calls lack lookahead. The optional `ProtectRepeated` policy keeps a
saturating counter of up to eight point hits per entry. A pressured miss
can spend one credit above the first on the FIFO head to defer replacement.
A second request for the deferred ordinal can replace that head. Another
deferral or successful admission supersedes the remembered ordinal.
This changes only whether to store an already checked result. Hits still
require exact equality. No filter or counter is queried as proof.

The managed stored scratch is at most the larger of 256 KiB and the
largest requested stored frame (up to 8 MiB). Decoded scratch is at most
the largest requested compressed frame's raw size (up to 8 MiB). Metadata
and permutations scale with the bounded request count. A single decoder
can be reused inside the lease, resetting its history for each frame.
A concurrent close revokes the reader immediately and defers disposal
of the decoder and file until the active operation exits. Retention,
codec workspace, index limits and caller-owned windows are separate.

See the [local restore experiments](../research/results/REPO-VERIFY-002-EVIDENCE-20270101-002.md)
and [verified partial restores](REPOSITORY-VERIFIED-RANGES-20270101.md).
The latter uses a separate path and never creates a whole-pack lease.

## Storage policy

| Source | Admission and lifetime |
| --- | --- |
| Repository-owned immutable local pack | Exclusive directory control, stable file and one owned read-only handle. Open unbuffered at the managed stream layer. A successful read or scrub concerns that handle, even after path replacement. A fresh open checks the replacement from scratch. |
| Mutable external path | Use `ReadExternalAsync`. Reopen, verify the entire expected object, reverify the selected frame, dispose, retain nothing. Require a stable snapshot during the operation for a coherent whole-object claim. |
| Complete staged remote download | `OpenDownloadedAsync` requires exact equality of requested and returned provider namespace/object name and immutable version, plus the trusted physical descriptor and full local verification. Reject missing versions and the S3 null version. The provider adapter must establish version semantics and private staging before admission. |
| Mutable URL or ref | Resolve a trusted immutable identity first. A path, timestamp, size, ETag or matching response length cannot establish it. Do not construct a version from a validator. |
| Partial or resumed download | Require the provider to pin each request and validate status, extent and returned version. Reassemble and verify the whole expected pack before opening. Neither a valid frame nor a successful range checksum promotes the pack. Use the separate range reader to restore slices under #13 and #148. |

The whole-pack path accepts a fully staged **P0** object. The caller
supplies provider transport and version semantics. Version mismatch denies
admission even with identical content. The strong digest remains mandatory
even with a matching version. See [HTTP preconditions](https://www.rfc-editor.org/rfc/rfc9110.html#section-13.1.1),
[partial responses](https://www.rfc-editor.org/rfc/rfc9110.html#section-15.3.7.3),
[message and representation digests](https://www.rfc-editor.org/rfc/rfc9530.html#appendix-B.3),
[S3 ETag semantics](https://docs.aws.amazon.com/AmazonS3/latest/API/API_Object.html#AmazonS3-Type-Object-ETag)
and [GCS generations](https://docs.cloud.google.com/storage/docs/metadata#generation-number).

## Failure, concurrency and recovery

* `FileShare.Read` is a sharing request, never cryptographic evidence. A
  same-length change to the requested warm frame, even preserving CRC32C,
  fails before return. The unsupported case of an external writer racing
  a controlled handle can change unrelated bytes or the underlying path.
  An individual read makes no freshness claim about other frames or newly
  named objects. `ScrubAsync` always reopens the verification path over
  the **same handle**, ignores the cache and validates the whole pack.
  A fresh path check requires reopening. Repository-wide index and catalog
  verification remain separate and unchanged.
* One operation at a time per handle. A competing operation fails without
  invalidating the active one. Different readers can verify the same frame
  concurrently. No shared lock, upgrade or cross-reader success exists.
  The final cancellation and disposal check is the completion point.
  Cancellation observed during admission drops the entire lease. As with
  other async reads, cancellation after completion does not undo a result.
* Any failed operation after entry, including lookup, limits, short reads,
  checksum, decode, logical mismatch, cancellation or failed full scrub,
  detaches the entire lease and closes the file. No future reads through
  it are possible. Counters describe completed work only. The caller has
  the generation, pack id and digest for diagnostics. A retry or alternate
  copy must independently resolve and verify through a fresh handle.
  Failure in a staged copy confers no authority to quarantine its origin.
  Rebuild, repair and catalog publication cannot trust these entries.
* A previously opened generation continues to serve its pinned snapshot.
  Reopen after append, compaction, retirement, rebuild or a version change
  for a different snapshot. No proof transfers, including on identical
  ChunkIds or when a PackId is accidentally reused.

## Resource envelope

`VerificationBudget` caps entry count and retained array payload bytes
independently. Either zero disables admission. FIFO evicts before adding.
An oversize frame bypasses admission without displacing smaller entries.
Empty frames still cost an entry. On eviction a single consumer can reuse
the detached private raw array only when the size is identical. Overwrite
the entire array before indexing it under a new ordinal. In window mode
an evicted compressed entry can also donate its separate encoded array
after the same exact-size and complete-overwrite checks. No buffer escapes
the lease or stays in a spare pool. Long arithmetic checks remaining space
before adding stored and decoded lengths. At most one entry per physical
ordinal lives in the dictionary and the FIFO. Their capacity and object
headers scale with peak admitted count. No array is sized from the
requested entry capacity on open.

For one **raw** hit, charge one stored witness plus one temporary result
of raw size. A compressed entry charges stored plus decoded bytes and
needs one fresh stored buffer and one result on a hit. Misses additionally
need bounded decoder workspace and may copy the output. The caller owns
returned arrays and controls their subsequent lifetime. Reader metadata,
GC overhead, filesystem buffers and caller results are outside the payload
counter. Existing limits apply independently to physical size, frames,
index, decode work, materialization and window size.

P0 keeps its existing bounded location and sorted arrays. The #645 adapter
retains a single-consumer direct A view per reader, including the root,
catalog and bounded index windows. Configure those limits for the total
number of concurrent readers. Fixed24 metadata costs `168 + 64*N` bytes
of arrays and fixed wire regions. If any frame is compressed, add `32*N`
bytes of stored bindings under `MaxMetadataBytes`. The full verification
scratch is temporary. Its stored buffer is bounded by the greater of the
largest stored frame and the batch (at most 64 KiB, payload and stored
limit). Scrub performs an independent verification while the pinned index
is still live. The total space for N readers scales with N, even when
their keys and packs are identical.

## Scope of qualification

The [reader lab](../../tools/repository-verification-lab/README.md)
tests the main P0 implementation and a separately assembled, pinned
[Fixed24 and direct A dependency](https://github.com/definitely-stable/ChunkShift/commit/46796dede33b4ffef11fbf0d446392343696e494).
PR #645 landed on the #643 branch. Its squash and the originally measured
commit `b86e4db` have identical Git trees.
The latter is absent from the main base. Its adapter and additional
tests compile when those catalog types are present. No stack history
or fixed format implementation is imported into this change.

[REPO-VERIFY-002](../research/results/REPO-VERIFY-002-EVIDENCE-20270101-001.md)
supports opt-in reuse on repeated SHA-256 and compressed BLAKE3 reads
for the tested data. Keep automatic admission, raw BLAKE3 performance
recommendations and one-pass adoption deferred. See the
[review of prior work](../research/REPOSITORY-VERIFICATION-PRACTICE-20261231.md)
for the storage and failure precedents.

Reject persistent or process-global verification authority for this
prototype. A bitmap or set alone loses the byte witness. Any extension to
resident pages or remote frame reuse must prove input immutability,
eviction, version changes, invalidation and recovery before changing this
rule. No signature, anti-rollback, remote provider or default cache claim.
