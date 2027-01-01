# Managed ingest and recovery of unpublished packs

This internal local protocol extends [#133 strict ingest](REPOSITORY-INGEST-CONVERGENCE-133.md)
using the permanent [#12 and #147 collection guard](REPOSITORY-COLLECTION-147.md).
It keeps the existing logical keys, Pack v1 Fixed24, direct A index,
generation evidence and single-ref visibility boundary. It adds private
local working files. Their names and checksums are implementation details.

## Choose ownership before writing

| Entry point | Caller requests | Cleanup authority |
|---|---|---|
| `PublishAsync` | Explicit physical placements, including intentional alternates | Ordinary retirement after admission |
| `PublishIngestAsync` | Logical convergence for an already completed batch | The caller owns staging and any unreferenced objects |
| `PublishManagedIngestAsync` | Logical convergence with a producer under a shared collection lease | An exclusive offline pass may return proven, never-adopted managed packs |
| `RepackAsync` | Explicit retention or collapse policy | Separate `gc-work-*` jobs and `RecoverCollectionsAsync` |

[The managed entry point](../../src/ChunkShift.Repository/Catalogs/ManagedIngest.cs)
accepts a cooperating producer that appends or scans into the supplied
`PackIngest` and awaits each write before returning. The store owns completion.
It checks the registered name and acquires the shared lease **before staging**.
This covers input, omitted frames, replacements, rebase, final admission
and acknowledgement. A batch or a file installed outside that interval
cannot be registered retroactively. A reader or in-progress producer
excludes recovery, including in another process.

On cancellation or ordinary failure, the writer can discard a private
group before starting its installation intent. First close the producer,
check the owner and require only recognized private names. An active
producer, a missing owner, an unknown entry, a started intent or an
ambiguous move prevents this path from cleaning the group. Never touch
a public object or other groups on this path. Process death bypasses this
cleanup and requires the explicit offline pass below.

The same [selection](../../src/ChunkShift.Repository/Catalogs/IngestPublication.cs)
verifies the complete basis against physical truth, compares duplicate
bytes and preserves all manifests and outside keys. Losing the CAS restarts
from the originals. A change to the basis can make a previously omitted
frame necessary. Lost acknowledgements still require `Reconcile` against
the named history.

## Private evidence and installation

The repository is a closed local directory with stable ancestors,
same-filesystem moves, no links and cooperating writers. The guard,
private workspaces and immutable live objects must remain under that
protocol. Checksums detect corruption and misplaced records. They provide
no protection against an actor able to forge records, roll back the
filesystem or mutate names during a lease.

1. The first managed producer atomically installs `ingest.domain` without
   overwrite. Every producer reads back the winner. Its random 32-byte
   salt and 32-byte SHA-256 tag bind the canonical absolute path and exact
   retention-policy digest. Copying an old workspace to a different
   repository with the same policy confers no authority there. A path
   or policy change requires reconciliation before relocation.
2. [Each group](../../src/ChunkShift.Repository/Catalogs/IngestWorkspace.cs)
   has a private `ingest-work-<operation>-NN` directory. Slot 00 owns the
   original batch. Each CAS basis that needs filtered copies gets a new
   slot. An owner checksum binds domain, operation and slot. The producer
   seals and verifies files under `stage`. The writer flushes a canonical
   repository root containing all group descriptors and a separate
   64-byte intent binding the owner and root ID before any public move.
3. For each pack, verify the expected physical representation, perform a
   no-replace move, sync both directories and confirm the same native
   object at its destination. Only then create and flush `<PackId>.ack`.
   The 32-byte proof binds owner, group root, PackId and observed native
   identity. File IDs can be reused. They only provide an additional
   reason to reject a changed object. A collision, a missing staged
   source, a matching digest or an index hit alone grants no authority.
4. On acknowledged publication of every original, the writer can retire
   that group's journal directly using its known names. Other groups
   remain available for reconciliation, including byproducts of no-ops,
   stale attempts and failed writes. Ordinary writes need no inventory
   scan. If cleanup stops after acknowledgement, an intact owner allows
   a later offline pass. An interruption after removing the owner but
   before removing its directory can leave an unrecognized empty
   directory for manual inspection. No public deletion relies on it.

## Explicit offline recovery

[`RecoverManagedIngestAsync`](../../src/ChunkShift.Repository/Catalogs/IngestRecovery.cs)
takes the exclusive guard before discovering workspaces. It returns counts
of completed groups, packs returned in this call, unproven moves and
unrecognized groups. Preserve unproven or unrecognized state for inspection.
Resolve a reported fault before retrying. Earlier verified groups or a
prefix of the current group may already have progressed.

* Check the domain, owner, names, sealed intent and membership under local
  limits. Only canonical scratch names inside the private producer area
  belong to an interrupted stage. Unknown entries hold the group for
  inspection. Never discover candidate packs by listing live objects.
* For **each** group visit every registered ref through genesis. Validate
  sequence, generation and root content, even outside the retention window.
  Any PackId ever adopted on any ref stays under ordinary retirement and
  grace. Missing heads, conflicting descriptors, a damaged chain or a
  history beyond `MaxHistory` stop recovery. First initialize any
  registered ref that legitimately has no generation yet. Historical
  payloads may already be retired. Index availability is immaterial.
* A private source after a collision keeps the public winner untouched.
  For an unadopted public pack require a matching positive receipt and
  reverify its exact descriptor and physical contents. Atomically rename
  the receipt to `.spent` and sync before moving the pack back without
  overwrite. Sync both directories. A subsequent pass can verify a
  returned private source and continue. A spent receipt cannot be replayed
  against a new live object if that private source is later lost.
* A crash after a public move but before its proof, or after spending a
  proof but before returning the pack, can strand an object. Leave the
  live object and journal for inspection. Never infer ownership from
  absence. An identity change after remount may also prevent reclamation.
* Once reconciled, rename the group to `ingest-done-*` and sync before
  discarding any private names. A second interruption here can only
  resume private cleanup. No repair step deletes unrelated standalone
  packs, manifest files, indexes, generations or roots.

## Bounds

One writer debits `RepositoryLimits.MaxManagedIngestBytes` (32 GiB by
default) across every group, including superseded attempts. For a nonempty
group with **p** packs the charge in file bytes is

```text
32 (owner) + RepositoryLimits.Size(p, 0) + 64 (intent)
+ 32 * p (one receipt per pack) + sum(pack.PhysicalBytes)
```

The writer reserves the owner before creating the workspace and clamps
the producer's physical budget to the remainder. It checks full group
charges before writing metadata or exporting packs and predicts the
exact filtered pack size before opening each replacement. Each filtered
group has at most one smaller output per input pack. For a nonempty
original group charged **G** and **b** distinct bases requiring replacements,
a successful job therefore charges at most
`min(MaxManagedIngestBytes, (1 + b) × G)`. At most 64 CAS attempts can
create at most 64 replacement groups in addition to the originals.
Each attempt spends the same shrinking allowance. The shared domain
costs 64 bytes once. Filesystem allocation rounding,
directory entries, separately limited index and manifest work, other
writers and abandoned previous sessions need additional capacity.

The RAM limit for a single membership image is `MaxRootBytes`, independent
of the lifetime disk charge. The producer retains the finite input and
current plan. Recovery streams groups, checks one group membership and
one historical root at a time, tracks one adoption flag per group pack
and one cursor per ref, then verifies one pack at a time. Full lineage
work can repeat per group. These are component bounds, without an RSS or
latency claim. Cancellation is checked between objects and during
verification. Complete the critical move and evidence barriers before
acting on cancellation.

## Reproduce the checks

[Integration cases](../../tests/ChunkShift.Repository.Tests/Catalogs/ManagedIngestTests.cs)
cover convergence, sibling adoption beyond the horizon, overlap and
unknown outcomes. [Failure cases](../../tests/ChunkShift.Repository.Tests/Catalogs/ManagedIngestFailureTests.cs)
exercise exact resource boundaries, collisions with private source loss,
transplants, replacement by identical bytes, damaged records, retry and
cancellation. The [process probe](../../tools/repository-pack-lab/v1_ingest_recovery_process.py)
uses fresh child processes, real file leases and abrupt exits. CPython 3.14
independently follows ref and generation pins, compares the A projection
to the selected physical pack frames and checks exact SHA-256 keys before
recovery and after a second pass. The probe also checks retained bytes
and ambiguous outcomes. [Python controls](../../tools/repository-pack-lab/test_v1_ingest_recovery_process.py)
require rejection of a wrong but internally consistent key, a changed head,
membership damage, index damage and pack damage. These checks cover process
interruption on the current filesystem. Device power-loss durability needs
separate qualification.

```sh
dotnet test tests/ChunkShift.Repository.Tests -c Release -f net10.0 --filter FullyQualifiedName~ManagedIngest
dotnet build tools/repository-pack-lab -c Release
(cd tools/repository-pack-lab && python3.14 -m unittest test_v1_ingest_recovery_process)
python3.14 tools/repository-pack-lab/v1_ingest_recovery_process.py \
  tools/repository-pack-lab/bin/Release/net10.0/ChunkShift.Repository.PackLab.dll
```
