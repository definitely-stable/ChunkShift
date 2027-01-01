# Conditional remote publication

Refs #13, #11 and #148. Internal prototype. The [pinned metadata
reader](REPOSITORY-REMOTE-METADATA-13.md) consumes the same objects as
local readers. Remote deployment adds a separate commit point. Local
success alone makes no remote state visible.

## Deployment prerequisites

Only a qualified origin with atomic conditional PUT, strong read-after-write
visibility and retained history can publish. Verify these properties for
the actual endpoint, credentials, region and caching configuration before
enabling `RemoteWritePolicy`. It is an explicit assertion by the operator.
Observed range support or a successful PUT cannot grant this authority.

* The origin must durably commit a whole object before acknowledging it.
  Reads must return that value or a complete later version. Distinct ref
  representations must have distinct, strong HTTP validators at the time
  of comparison. The atomic condition must apply to the value on the
  server, including for two simultaneous writers. A stale intermediary
  cannot mediate this transaction.
* Deny mutation of immutable names, deletion, ref rollback, unconditional
  writes and object expiry. Only cooperating writers may advance a ref.
  Preserve **every** prior object, including unreferenced installations.
  This prototype has no remote GC, distributed reader lease or authority
  to release space. Local retention and grace alone give no such authority.
* Use HTTPS, except for literal loopback HTTP in tests. Supply an approved
  directory URI without credentials, query or fragment. No redirects,
  cookies or implicit decompression. One optional `RemoteObjectGrant` signs
  only the query of the exact key. It receives null for a GET, `*` for a
  create and a quoted strong validator for replacement. Credential providers
  must cooperate with cancellation, avoid logging secrets and scope each
  grant to its method and condition. Request errors omit signer details.
* For an unqualified endpoint such as an ordinary static CDN, use only
  [pinned read admission](REPOSITORY-REMOTE-METADATA-13.md). An ETag is
  a transport validator. An independent trusted head and freshness policy
  remain necessary. The storage service does not authenticate the history.

## One direct successor

`RemotePublisher.PublishAsync` accepts a trusted local repository, a ref
name, a locally published candidate and the caller's trusted remote parent.
For genesis the parent is absent. Hold a local pin throughout. The local
immutability and directory trust assumptions of the generation layer apply.

1. Require the exact local head, parent ID and next sequence. Reload the
   local parent when present. Obtain the current remote ref with a fresh
   GET. Check the 128-byte encoding, name, sequence, digest and strong ETag.
   A missing ref can initialize only genesis. An already selected candidate
   takes the verification path without writing anything.
2. Enumerate the active closure and fingerprint each **complete serialized
   object**. Run local pack, exact projection and manifest checks before
   the first PUT. Verify complete CSM profiles against the local decoded
   bytes with a bounded stream. This catches impossible cuts even if every
   listed chunk has the expected length and digest. Reject a changed local
   head when opening that profile pass. No local paths or server listings
   select additional objects.
3. For each pack, segment, catalog, manifest, root and generation, in
   that order, issue `If-None-Match: *`. Hash the open immutable input
   again after authorization and before dispatch. A condition failure
   (412) is only evidence that the name is occupied. Download and hash
   **all** the bytes after success or 412 and on an already-current replay.
   Reject any difference, including a pre-existing name collision. No
   overwrite, LIST, HEAD or DELETE is needed. A publisher that races a
   ref change may leave complete unreachable objects.
4. Send one final conditional PUT of the named ref. Genesis uses
   `If-None-Match: *` and a successor uses `If-Match` with the observed
   strong parent validator. A successful compare-and-swap is the remote
   visibility point. Read the ref back and require the exact candidate
   and a fresh strong validator before returning confirmed success.
   Another writer that selected the identical head converges on replay.
   Never fall back to an unconditional write or roll back the ref.

## Recovery

| Observation | Result and action |
| --- | --- |
| Failure before dispatching the ref | The candidate may have left immutable objects. Retry after rechecking the basis. No cleanup by name. |
| A different initial head or a rejected conditional write followed by a different winner | `RemotePublicationConflictException`. Obtain the winner via the trust channel, reload its closure and reapply only the intended logical additions. Verify and publish a new direct successor. A new validator alone cannot authorize an old candidate. |
| Lost acknowledgement, unreadable readback, or a later head after accepted dispatch | `RemoteOutcomeUnknownException` carries the candidate. A later ref can cover an already committed generation. Reconcile against trusted current state and ancestry before another attempt. |
| Caller cancellation during or after ref dispatch with no definitive rejection | `RemotePublicationCancelledException` carries the candidate and caller token. Reconcile exactly as for an unknown result. |
| Same candidate observed before writing or after a 412 | Verify the full closure and final selection. `AlreadyCurrent` is true. No extra commit is needed. |

Retrying the same call requires the same locally selected candidate.
A local head that has advanced must be handled through a retained copy or
a trusted reconciliation of the lineage. A stale writer cannot derive a
trusted winner from the HTTP status or merge independently selected roots.
The publisher accepts one transition per call. Selection of a trusted
successor and the decision to retry belong to its caller.

## Budgets and costs

One operation per publisher and one request in flight. One handle owns one
connection pool with a 64 KiB transfer buffer and a default 30 s request
deadline including authorization. Metadata pins and pack-range sessions
have separate budgets. The default publication caps are 4,096 immutable
objects, 4 GiB serialized bytes and 4 GiB cumulative logical CSM bytes.
The absolute inventory limit is 65,536 objects. Check remaining capacities
by subtraction before charging a new object or manifest. The ordinary
local verification, sorting, index, range and codec limits still apply.
The profile pass keeps at most one waiting and one current private 8 MiB
window in addition to the local reader and Core verifier. It never writes
a decoded file to disk.

For N immutable objects and B serialized bytes, a clean first attempt has
N conditional immutable PUTs and N full GETs, two ref GETs and one ref
PUT. A replay of an already selected generation has N full GETs plus two
ref GETs. `VerifiedBytes` counts B only. `Created` counts accepted immutable
creates. Failed uploads, headers, TLS, local reads, redeliveries and retries
have additional costs. Rechecking an entire closure is deliberately
conservative. Large remote histories and selective incremental publication
require independent work and evidence.

## Validate

Run the [TCP publication tests](../../tests/ChunkShift.Repository.Tests/Remote/RemotePublicationTests.cs)
and [metadata tests](../../tests/ChunkShift.Repository.Tests/Remote/RemoteMetadataTests.cs)
on both Repository targets.

```sh
dotnet test tests/ChunkShift.Repository.Tests -c Release --filter FullyQualifiedName~Tests.Remote
```

Loopback conformance covers process-visible HTTP behavior. It cannot
establish provider durability, capacity, network latency or account policy.
