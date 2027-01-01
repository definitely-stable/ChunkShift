# Verified partial restores

Refs #139, #13, #148. Internal execution prototype, 2027-01-01. It uses
direct A where available and leaves Fixed24 and all logical identities
unchanged. [Whole-pack sessions](REPOSITORY-READER-VERIFICATION-20270101.md)
and partial restore have separate authorization and lifetime rules.
See [staged reconstruction](REPOSITORY-RECONSTRUCTION-148.md) for the
current input, window binding, optional multipart and installation rules.

## Scope of a successful result

A successful partial restore validates the full decoded contents of each
requested unique frame and writes the requested slices. It makes no claim
about other frames, all physical bytes, publication, repair, authenticity
of a ref or eligibility in another generation. No partial result can create
a `VerifiedPackSession`. No successful request carries over frame trust to
the next one. A transport tag or version never establishes a digest.

Supply an **already accepted** generation and descriptor. P0 currently needs
the immutable index obtained by full verification of a trusted copy on the
publisher or local side. In a generation-backed repository, open the exact
`RepositoryHead` against locally cached catalog and index objects. The view
pins the immutable root. An endpoint must match generation, PackId,
PackDigest, suite, physical length and frame count. A new snapshot needs a
new resolution. The catalog adapter does not read local pack payloads.

## Execution

1. A bounded `ChunkSlice` contains the suite-qualified key, expected whole
   length, offset within that chunk, count and target offset. Validate
   contiguous target coverage from zero and all logical bounds. `FromRun`
   accepts a resolved manifest run, skips preceding bytes and handles
   partial first and last frames. It does not parse a manifest or build
   the seek index tracked in #134.
2. Snapshot the slices before the first await. Deduplicate by key and
   reject contradictory lengths. Preserve every occurrence. The catalog
   adapter sorts the distinct keys, calls `BatchLocate` once per nonempty
   window, and checks active descriptors and limits. It also checks total
   decoded bytes per candidate pack across index segments. The full-index
   admission and scrub limit, `Index.MaxDecodedBytes`, is separate from
   this partial reader's 8 MiB decoded window and `Pack.MaxDecodedBytes`.
   P0 looks up keys in each supplied verified index. Neither path requires
   per-chunk remote metadata.
3. Build a transport-independent `PackFetchPlan` per selected pack.
   Prefer the most outstanding keys, then the least estimated cost,
   then ascending PackId. The cost in byte equivalents is aligned bytes
   plus a configurable gap cost per transfer. The comparison policy
   prioritizes sources in caller order. It may retain more packs. Greedy
   selection can reject a window even when a different global combination
   would fit. A caller can split such a window.
4. Sort by physical offset, expand to complete blocks if required, merge
   overlaps and gaps at or below policy and split transfers at the request
   cap. Keep disjoint intervals per pack. `RangeRead` is an exact-read
   contract. Implementations must fill the private destination or fail and
   honor cancellation. The provided adapters are local `RandomAccess` and
   HTTP with single ranges or explicitly enabled multipart. The plan carries no credentials or HTTP syntax.
5. Copy each completed interval away from the transport. Verify the optional
   block coverage over that private snapshot, including gaps and the short
   last block. Always verify CRC32C of every selected stored frame. For raw
   frames require exact length and hash the bytes. For Zstd enforce bounded
   single-chunk decoding, exact output length and the logical digest.
   Only then can that result satisfy its occurrences. Without independent
   block coverage, unrequested overfetch has no integrity claim and an
   alternative encoding producing the right checked content is not proof of
   the original physical representation.
6. A forward-only destination receives the completed window once all frames
   pass. A private seekable target can receive verified disjoint extents
   in completion order. Discard it on failure or cancellation. Applications
   own final installation, durability and handling of failed writes. No
   observer should see a temporary file as published state.

## Optional authenticated blocks

The experimental outboard is a bounded two-level list of 32-byte BLAKE3
leaves over consecutive full blocks and a possible short final block. It
has no pack wire fields. A trusted builder checks the entire expected
SHA-256 PackDigest while deriving the leaves from the **same private
snapshots**. Rebuild from the complete verified bytes. The parent is
BLAKE3 over the following concatenation.

```text
ASCII "ChunkShift/experimental/range-index/1" || 0x00
|| PackId[32] || PackDigest[32] || physicalLength_LE64 || blockBytes_LE32
|| leaf[0] || ... || leaf[n-1]
```

The trust input is the externally pinned parent and exact geometry. A
root bundled only with the untrusted response has no authority. The caller
must bind the root to its accepted repository metadata and source policy.
There is no production distribution mechanism for that root in this PR.
Validate the exact sidecar size before allocation and verify the parent
before retaining the private leaf list. Never silently downgrade a rejected
proof. A missing optional list allows frame-only checks. `RequireProof`
rejects its absence on any input. The verified leaf list can be reused
for the exact physical object, including after a transport failure. It
contains no payload or mutable success bits. Every fetched block is hashed
again. This is a rebuildable experiment distinct from Bao interoperability.

## Failure boundaries and limits

| Resource or event | Contract |
|---|---|
| Logical window | Up to 256 slices, 8 MiB target and 8 MiB of unique full raw frames, even for one-byte slices |
| Source resolution | Up to 64 fixed pack endpoints per reader or 4,096 dynamic bindings per window. Up to 4,096 matching physical candidates per window. Caller-owned immutable catalog/index metadata uses its own limits. |
| Proof storage | 16, 64, 256 or 1,024 KiB blocks. Up to 2 MiB of leaf bytes per object and 8 MiB of attached lists per reader. Building also needs two block buffers. |
| Transfer | Up to 16 MiB per pass, up to 8 MiB stored per selected frame. One transport array plus one private copy per active interval. Transfers default to 4 MiB maximum. In-flight array payload per pass is at most 32 MiB plus at most 8 MiB decoded, up to 8 MiB stream output and bounded codec workspaces. These are live array bounds, not process RSS or a bound on cumulative allocations. |
| Work | At most 8 interval workers per reader, no task per chunk. One operation per reader. At most two explicit re-plans after integrity failures, disabled by default. Sum transfer budgets across passes, readers and transport retries for deployment sizing. |
| Miss | No eligible location is a `KeyNotFoundException` before output. Unknown metadata, corruption and transport failures are distinct errors. |
| Integrity | Fail closed by default. Explicit alternate mode excludes the rejected pack for this operation, reports rejected IDs and overwrites all targets from a fresh plan. An exhausted or unavailable fallback reports an integrity failure and retains diagnostic context. No automatic quarantine or persistent negative cache. |
| Cancellation and liveness | Propagate caller cancellation. Bound each HTTP attempt including response body and admission. An independent no-progress deadline starts before input probes and local lookup and advances only on a newly verified unique key, including across alternate passes. Custom transports and sinks must cooperate with cancellation. |
| Counters | `Packs` and `Ranges` accumulate planned work across passes before splitting for transport. `TransferBytes` counts completed transfer portions. `AuthenticatedBytes` counts bytes of intervals whose whole block coverage passed. Actual network attempts and consumed 206 bytes are separate. |

## HTTP behavior

Use HTTPS or literal HTTP loopback for tests. The caller supplies immutable
object URLs, strong quoted ETags and optionally a required provider version.
Additional same-origin objects can share an `HttpRangeSource` pool and
download limit via `Bind`. Set Range, If-Match and identity encoding. Require
a single 206, exact Content-Range and total, matching ETag and requested
version, exact declared length when present and exact body termination.
Reject redirects, multipart or transformed content, ambiguous validators,
trailers, bad extents and truncation. No automatic decompression, cookies
or redirects. Failure messages omit the signed URL.

The limiter halves the allowed concurrency on throttle and timeout and
grows it by one after sustained success. The configured upper bound is at
most 16, shared across the origin session. Each range gets at most eight
application attempts (default three). Retry only classified transient
connection failures and timeout or selected 408/429/5xx responses, with
bounded backoff and jitter. A Retry-After beyond the attempt bound stops.
Permanent authorization failure and invalid response data cannot enter a
blind retry loop. `SocketsHttpHandler` can replay an idempotent GET before
any response bytes, even inside one application send. Count wire requests
at the server. An early EOF that already exhausted internal replays does
not start a second application retry loop.

## Evidence and remaining work

[Protocol](../../tools/repository-verification-lab/RESTORE.md) ·
[REPO-REMOTE-002 results](../research/results/REPO-REMOTE-002-EVIDENCE-20270101-001.md).

The measured setup uses a local HTTP/1.1 endpoint and a local direct
index. End-to-end S3 and R2 credentials, refresh, request pricing, provider
capabilities, multipart, remote metadata distribution, upload/CAS,
manifest seeking and seed/patch resolvers are separate M7 work. No
storage defaults, external provider compatibility or format freeze follow
from these tests.
