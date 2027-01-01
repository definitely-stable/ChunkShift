# Local collection and retirement

Private implementation for #147, #12 and [RFC-0001 §12](RFC-0001-target-architecture-2026.md).
See [generations](REPOSITORY-GENERATIONS-CANDIDATE.md),
[direct A](GLOBAL-INDEX-V1-CANDIDATE.md) and
[locality](REPOSITORY-LOCALITY-146.md). No public API or change to
Fixed24, hash suites, logical IDs, CSM, GIX, GIC, root or generation bytes.

## Opt in and define retained refs

`PublicationFiles.CreateCollectible` installs a fresh private directory
with 1 to 256 named refs (default `main`). It flushes a permanent guard
in an adjacent staging directory, syncs the directory, installs it without
replacement and syncs its parent. The inventory is fixed. Ref updates and
repacks must target registered names. Until **every** declared ref has a
published head, retirement fails closed. A store without this policy supports
the existing append-only operations and refuses collection.

The deployment must own the stable namespace and exclude legacy clients,
out-of-band mutations, restoration of old refs, aliases, replacement of
the guard, PackId reuse and direct deletion. The host must provide the
documented file identity, lock, atomic replace and directory sync semantics.
On a store shared by several processes, all of them must use the same
protocol. The lock and checksum are coordination and corruption checks.
They confer no authority against an administrator or a malicious server.

`collection.guard` is local policy. Read legacy `CSGC0001` (52 bytes,
`main` only) and write `CSGC0002`. The first 20 bytes are the eight ASCII
version bytes, nonnegative Int64 grace in TimeSpan ticks and positive
Int32 generation count. Version 2 appends a UInt16 ref count followed by
each name as one length byte and 1 to 48 ASCII bytes in generation ref
grammar. Names are strictly increasing in ordinal order. Integers are
little endian. Both versions end with SHA-256 over all preceding bytes.
Reject trailing data, invalid lengths and unknown versions. Never replace
this file. Restart recovery does not reset a grace interval to zero.
Use a positive grace at least as long as the maximum anonymous operation,
CDN cache lifetime and propagation margin. Zero is for fully coordinated
local deployments only. The local protocol models this wait. It does not
authorize DELETE on remote providers.

## Migrate an existing repository

1. Freeze writers and maintenance through client cutover. Supply exact
   current heads by name to `RepositoryStore.MigrateAsync`. It reconciles
   the complete local ref filename inventory against these pins before
   copying and immediately before installation. This offline check detects
   omissions and drift. It cannot fence an uncooperative legacy writer.
2. Reserve space for an independent sibling copy plus scratch. Stage
   only objects reached through the pinned generation chains. Copy each
   immutable file once using a shared 64 KiB buffer, with no hard links.
   Keep every generation and exact ID through genesis. Open and fully scrub
   each staged generation, including historical projections, packs and CSMs.
   Exceeding `MaxHistory`, a damaged projection or missing historical payload
   (including previously collected packs) prevents installation. Repair
   first. A managed source cannot reduce grace or the retention horizon.
3. Flush dependencies, write and reread staged refs, sync the directory,
   install without replacement and sync the parent. Cancellation before
   install leaves the source authoritative. Process death can leave private
   staging files. After an ambiguous rename or parent sync failure inspect
   the destination and reconcile all pins before any switch or retry.
4. Switch only cooperating clients to the verified sibling. Legacy readers
   keep their independent source files. Migration never deletes the source
   or imports unrelated orphans. Retire that directory separately only when
   old clients have drained. There is no in-place activation.

## Mark and merge

* The immutable current root controls a repack. Each retained predecessor
  keeps its own complete original pack set. Those protected packs are
  subtracted at sweep, so a current-only repack cannot rewrite history.
  All current pack keys are roots by default, including loose keys absent
  from CSM. Explicit `manifestsOnly` requires a nonempty retained manifest
  set and exclusive authority to discard unreferenced loose data. It
  reads **all** current CSMs to verified EOF. It never removes manifests.
* Scrub the entire active projection against verified pack truth first.
  Stream exact (suite, ChunkId) keys to the private
  [external sorter](../../src/ChunkShift.Repository/Collection/LiveKeySet.cs).
  A record is the numeric little-endian suite (2 bytes) and the original
  32 bytes of the ID. Compare suite numerically, then ID bytewise. Collapse
  duplicates. The default array holds 65,536 keys. Maximum 1,048,576.
  Carry full groups of 16 immediately across 16 levels. Keep counts and
  SHA-256 pins in the process. Drain through the final MoveNext returning
  false before trusting a read. No old scratch can resume a collection.
* [Join](../../src/ChunkShift.Repository/Collection/PackLiveness.cs)
  the sorted marks with the entire ordered GlobalIndex stream. Reject an
  unmatched mark even at the end. Count every matching physical copy and
  its stored bytes. Select all copies unless `collapseAlternates` is
  explicitly requested. Then keep the first verified location per key.
  This conservative choice has no workload-specific economic threshold.
  A site using intentional copies for locality should keep collapse off.
* Keep counters per bounded root pack. Externally sort the selected rows
  by PackId then ordinal. Stream only the 4-byte ordinals of partially
  live packs to private scratch. Run files, selected-row spills and this
  spool share the temporary-byte limit. Release the spool contents before
  rebuilding and reserve space for the final marks through admission.
  Installed packs and immutable index objects need separate capacity.
  Any limit violation aborts without granting deletion permission.

## One plan per decision

`PlanRepackAsync` and `RepackAsync` use the same full scrub, sorted
mark/merge join and private ordinal spool. The preview performs no
publication or deletion. It returns the ref, basis, policy digest and
all observed heads (including uninitialized names), selection and
scratch settings, unique live count, ordered per-pack decisions, digest
of selected partial-pack ordinals and peak logical scratch length during
planning. The peak covers marks, physical ordering runs and ordinals.
It excludes installed objects, filesystem overhead and later index
construction. No ordinal array is retained. The plan has one entry per
bounded root pack and one observation per registered name.

Each entry records the exact pack, live and selected frame counts and
stored extents. `Keep` preserves all locations in a pack. `Retire`
omits the complete pack from the proposed root. `Replace` retains a
proper subset under a fresh physical identity. Unselected live copies
are accounted for separately from unreachable frames. Full retirement
requires no payload rewrite. For partial packs report estimated savings
divided by the sum of source verification bytes, selected stored reads
and new physical pack bytes. This ratio excludes the common scrub,
index and publication I/O. It describes the requested plan without
introducing a dead-space threshold or a new locality policy.

Gross retiring bytes include every old pack that the new root omits.
The replacement pack cost is known before writing because the encoded
frame lengths do not change. Net savings assume eventual release of the
old bytes. The entire previous root remains held at a depth of two or
more, or if any protected name is uninitialized. Otherwise subtract
packs still named by other heads to estimate release after grace.
A repack plan alone grants zero immediate deletion authority.

A caller can submit a preview. The executor recomputes it and rejects
any difference before rewriting. It also checks the spool against the
decision digest after copying. Immediately before a repack CAS, acquire
the bounded set of ref locks without waiting, recheck policy and every
head and release after the swap protocol. A failed acquisition or a
stale observation requires a new plan. Ordinary append and index work
retain the single-ref CAS. Preview does not take the write locks.

`PlanSweepAsync` and `SweepAsync` independently recompute the same
PackId-ordered, physically present victims for a retirement ticket.
An unexpired grace gives zero eligible bytes. Eligibility still requires
exclusion, a fresh observation check and a durable directory barrier for
each group. Absence after an earlier partial unlink counts as already
reclaimed. A changed extent aborts the operation.

## Rewrite, publish, retire

For each completely live pack, keep the exact descriptor. Omit unselected
packs. For each partial pack create one fresh identity. Reopen and verify
the source, including decoding and logical verification, before allowing
transfer. Copy only independent Raw and ZstdSingleChunk frames under the
same suite. The verified source checks the actual encoded bytes and CRC
again before transfer. The writer emits new offsets, checksums and digest
without recompression. Seal, sync, read back and promote without overwrite.
A future encoding with missing dictionary dependencies must refuse transfer.

Rebuild the direct index in a fresh namespace. Sync the index, root and
generation in order. Admit and scrub the candidate, repeat the complete
mark join and conditionally replace the ref. A concurrent winner forces
a fresh plan. Never rebase a stale deletion decision. Metadata compaction
continues to preserve the root without touching pack bytes.

A visible pointer alone cannot authorize unlink. `Retire` takes an exact
published ancestor, checks the authenticated chain to the current head,
syncs the directory even after a lost response and starts a monotonic
grace interval. The historical root and its published successor are the
durable retirement record. The process-local ticket binds the observing
store, selected ref, ancestor, guard digest and **every registered head**. After a restart or any head advancement
obtain a fresh ticket and wait the full interval again.

`SweepAsync` scrubs every generation inside the configured horizon
of every registered ref, one view at a time, and subtracts all their pack IDs from the historical root. It fails on history
limits, missing retained objects, corruption, stale receipt or pin conflict.
Only after a final exclusive lease, unchanged heads and expired grace can
it unlink remaining historical pack files. Retry tolerates already absent
victims. Sync after removal. Keep metadata for history and reconciliation.
Neither normal marking nor sweep needs directory or bucket LIST.

## Shared histories

Sweep and migration traverse from newest to oldest with one pending
cursor per registered ref at most. Check every original depth against
`MaxHistory` before merging. Migration requires the full sequence depth.
Sweep needs the lesser of sequence and retention count. Each authenticated
parent has sequence exactly one below its child, so by the time a head
is processed, all paths to that head have reached the queue. Combine
only identical (sequence, generation ID) pins. Continue with the longest
remaining window, including the current generation. Process a full scrub
even if no deletion candidates remain. No visited set grows with depth.

A shared root or common pack does not imply a shared generation. Each
independent projection is still opened and verified. Keep every original
ref in the ticket, including aliases. Revalidate them before every unlink
group. Nothing learned by the traversal can authorize a different sweep.
The physical sort buffer for scrub and repack is capped by the root's
location count, with at least one slot and the same spill limits.
See the [shared-window comparison](../research/results/REPO-GC-002-EVIDENCE-20270101-001.md).

## Reader and writer protection

Every managed snapshot and read view has a disposable shared lease. Dispose
views promptly. Scrubs and range readers acquire their own leases.
Open local pack readers hold the original file handle. On POSIX that
handle survives unlink. On Windows incompatible sharing defers unlink.
All managed publications and repacks hold shared leases across staging,
admission and the ref swap. A writer can hold `BeginWriter` before preparing
its first pack. New IDs outside published history are never sweep candidates.
The permanent file uses explicit nonblocking flock on Linux and Windows
share exclusion. The exclusive lease covers the final check, barriers and
unlink phase only, in groups of at most 32 pack IDs. Each group
reacquires the lease and rechecks the policy and entire head vector.
Heavy marking, joining, publication and scrubbing allow
concurrent readers. The coarse lease can delay deletion under continuous
load, including when a reader needs only the new generation.

If a process dies, its leases disappear. Before swap the old ref is
authoritative. After a swap reconcile its actual outcome. Abandoned files
may leak. Never infer ownership from file age or a failed attempt. Reclaim
private orphan scratch separately only after proving abandonment. The
prototype deliberately leaves unknown staging files and orphan packs
untouched. No general orphan discovery, metadata deletion, distributed
leases or remote object-store adapter is provided.

## Verification

[Tests](../../tests/ChunkShift.Repository.Tests/Collection) cover sort,
tamper, cancellation, lost acknowledgements, publication races, multiple
copies, CSM closure, single-copy damage, concurrent leases, grace, bounded
history, shared packs across refs, stale secondary heads, partial retry,
migration handoff races and damaged historical projections. [Process probe](../../tools/repository-pack-lab/v1_collection_process.py)
uses fresh child processes with automatic runtime sharing locks disabled,
terminates processes around migration and ref installation and checks cross-process
reader and writer exclusion. It models process loss, not host power failure.
[Evidence](../research/results/REPO-GC-001-EVIDENCE-20270101-001.md)
separates large synthetic mark measurements from small payload trials.
