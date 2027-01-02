# Verified reconstruction from a pinned generation

Private implementation for #134, #139 and #148. Related [CSM ranges](CSM-LOGICAL-RANGES-134.md),
[reader verification](REPOSITORY-READER-VERIFICATION-20270101.md) and
[transport constraints](REPOSITORY-VERIFIED-RANGES-20270101.md). This adds no
public API, identifier or persisted field. The reader uses GlobalIndex A
and the existing Fixed24 pack layout. See the [acceptance matrix and
evidence](REPOSITORY-RECONSTRUCTION-QUALIFICATION-148.md).

## One operation

1. Open a retained generation. Keep the read view and its lease alive while
   `ManifestWindows` owns the admitted CSM stream. Resolve the requested
   half-open interval with #134. Bind a `VerifiedRangeReader` to the same
   generation. A different generation fails even for an empty request.
2. Keep ordered target occurrences. Within a window, one unique key owns
   all its slices, including partial endpoints. Distinct occurrences with
   inconsistent raw lengths are invalid. Repeated keys in later windows
   may be read again. This bounds deduplication state even for a long CSM.
3. Optionally probe existing output, seed, cache or patch payload in caller
   order. These are narrow, internal sources of candidate **whole frames**.
   A borrowed file handle is never repositioned. Its extent map is bounded
   and may contain several locations per key. A cache or a patch workflow
   can supply the same delegate. The probe cannot mark itself verified.
4. Copy candidate bytes to a private snapshot, verify exact raw length
   and the digest for the requested suite, then use that snapshot for
   every slice. On a hit remove only that requirement. A retained input
   buffer cannot mutate verified output. All-hit windows skip the index.
5. For misses issue one sorted, distinct `BatchLocate` on the pinned A
   view. Resolve each relevant PackId through a caller-supplied binding
   at most once in this window. A null result is explicit absence.
   Compare the complete descriptor to the pinned membership and check
   the outboard against its pack, digest and length. Clear bindings on
   both success and failure. `LocalRanges` opens handles only while
   executing bounded reads. External endpoints belong to the caller.
6. Apply the deterministic primary or greedy placement policy, align to
   outboard blocks when requested, then merge adjacent ranges within the
   byte and request cost budgets. `PackFetchPlan` contains immutable
   physical identity, ordered ranges and frame descriptors. Execution
   verifies physical extents, any required outboard, stored checksum,
   encoding, bounded decode, length and logical identity. A partial fetch
   can never grant a whole-pack verification lease.
7. For forward output, issue one ordered write per complete verified
   window. Earlier windows can already be visible if a later read, CSM
   check or destination write fails. The caller must discard incomplete
   results. For a new file, use independent positional writes into a
   unique private sibling. Check final length and flush. For a full file
   also run strict `ChunkManifest.VerifyAsync` before installation. This
   catches structurally valid but impossible profile cuts. Partial
   intervals make no whole-file profile claim. Install without replacing
   any existing destination. No code modifies a seed in place. Local
   publication assumes a trusted parent directory and cooperating writers.
   A process death may leave private staging. Power-loss durability does
   not follow from these process-level guarantees.

## Failure and space bounds

Only `NotFound` falls through by default. An integrity mismatch is
`Corrupt`. A timeout is `Unavailable`. Other I/O or authorization
failures are terminal. Cancellation aborts the operation. Explicit
recovery from corruption or unavailability requires an observation
callback. It receives the source kind, source ordinal, occurrence,
request and actual outcome before continuation. Reporting failures
abort the restore. Remember one deferred classification per affected
key while trying alternatives. When no eligible pack covers such a key,
report corruption before temporary unavailability and either before an
ordinary miss. A key with an eligible replacement cannot relabel a miss
for another key. The pack path reports rejected pack identities on
recovery and preserves the integrity error when alternate access fails,
including authorization errors.

One window admits 256 occurrences, at most
`VerifiedPackSession.WindowBytes` each of output and distinct decoded
bytes, up to 4,096 candidate locations, up to 4,096 positive and negative
bindings combined, and 16 MiB of planned transfer per pass. Exceeding
either location or binding cap fails with `FetchLimitException` before
network dispatch. No copies are silently dropped. The caller can retry
with a smaller window, discarding any private staging first. The inline
outboard budget is shared. At most eight ordered inputs each have at
most eight occurrences per key. A file map admits 4,096 extents. A probe
owns at most one frame plus its verification snapshot during the call.
The limits exclude memory retained independently by the caller.

Input discovery is sequential. Independent fetches are bounded by the
window policy and by endpoint admission. A new verified key advances
the timeout once, even if it is fetched again in a recovery pass.
The watchdog also covers the final stream write. All sources and sinks
must honor cancellation. A stalled or failing sink may already contain
a verified prefix and cannot provide transactional rollback.
At most two additional pack plans may be attempted. Do not retain
borrowed slice arrays beyond their callback. The reader and manifest
sessions each have a single consumer.

## Observability

`RangeResult` reports the number of input hits, physical candidates,
selected frame occurrences over all passes, merged ranges, verified
repository frame bytes and reorder capacity. `SegmentBytesOpened`
is the delta of verified A segment images opened during lookup. It
excludes initial root and catalog admission and is zero for a cache hit.
Transfer bytes are successful transport reads, distinct from an endpoint's
actual body traffic including partial attempts. `RestoreSummary` sums
window counters. Its key and pack counts can include the same key or
pack in more than one window.

## Placement and transport

Choose the comparison policy before measuring or restoring. For static
inputs, primary-only preserves the caller's endpoint order. For dynamic
catalog binding, primary-only records the eligible hits from BatchLocate
in per-key order. An earlier key cannot grant its pack priority over
another key's first hit. A rejected pack is excluded from all keys in
the retry. This requires at most one extra key and PackId per candidate
in this comparison mode. The normal greedy algorithm favors useful key
count, then bytes plus the configured per-request penalty, then PackId.
An optional local-first policy ranks local packs ahead of remote packs
before applying the same greedy criteria.

Reserve complete stored frames and any proof coverage for **all** selected
packs before spending transfer capacity on optional gaps. First take
the union of touching and overlapping intervals. A positive gap between
these runs is eligible up to and including `GapBytes`. It must save a
transfer after splitting at the smaller of the policy and endpoint caps.
Equality at this limit permits a tie in estimated bytes plus per-call
cost. To require a strict saving at request price `C` and positive
per-byte price `b`, choose `ceil(C / b) - 1` for the largest eligible
integer gap. Clamp that value to the supported interval of 0 to 1 MiB.
A zero limit still allows the union of touching and overlapping data.
Compute this with ceiling division before any multipart grouping. Cost
estimation can consider the current spare capacity. Once mandatory coverage
is fixed, spend the actual remainder in selected pack order and then
ascending offset. An independent `ExtraBytes` ceiling limits those
additional bytes over the entire window per pass. The 16 MiB transfer
ceiling still covers both required and extra bytes. Proof alignment is
required coverage. No extra reads may be charged against decode or
reorder capacity. Replanning after rejection starts a new bounded pass.

In an ordinary bulk restore use BatchLocate and this plan for the
whole logical window. Zero price keeps exact runs and can still require
one GET per disjoint frame. Select a positive price for a measured
endpoint where latency or request charges justify extra bytes, or use
a supported disjoint transport. For example, with 960 KiB gaps and
a 2 MiB overfetch allowance at most two such gaps can be bridged even
when many more merges would save calls. No price or reduction in GETs
is guaranteed on an arbitrary fragmented layout. Greedy choice of
replicas can still miss a globally feasible cover.

A RangeEndpoint can implement an exact batch read. Group consecutive
intervals of one pack, up to eight and at most the configured request
budget (4 MiB maximum). A large individual interval is split into
ordinary reads at the request cap. HttpRangeSource.Endpoint and BindPack
mark their endpoints remote and share admission, connection reuse and
the smaller per-endpoint read cap. The pinned object identity and any
outboard are unchanged. Each read is snapshotted before verification.
The plan contains no HTTP headers, credentials or capabilities.

### Optional HTTP multipart

The caller opts in. A single pinned origin remembers observed support.
A 200 with a matching validator and consistent object extent, an exact
single requested interval or their single envelope, 416 with no
contradictory size or 501 disables batching for that session. Discard
the response and release admission before retrying singles. The first
request may race a concurrent downgrade. A successful multipart request
cannot undo it. A smaller endpoint byte limit may also select singles
without disabling multipart.

Require the same strong ETag, optional provider version, identity coding
and exact length checks as for an individual request. This reader accepts
a strict subset of multipart/byteranges. One ASCII boundary of up to
70 characters, CRLF framing, at most one optional empty opening line
([RFC 9110 §14.6](https://www.rfc-editor.org/rfc/rfc9110.html#section-14.6)),
one exact Content-Range per part, optional
matching Content-Length and optional application/octet-stream. Headers
are bounded by 1,024 bytes per line and 2,048 bytes per part. Payload
lengths come from the original requests. Only complete, disjoint,
one-to-one responses qualify, in any order. Unexpected preamble, epilogue,
coding, entity headers, trailers, overlapping or duplicate parts and
surplus bytes are failures. Failures never prove a capability mismatch.
Check the entire framing before copying. The private MIME buffer is
bounded by requested bytes plus 2,124 bytes per part and 79 bytes
for the opening line, closing boundary and overrun check. It is separate from the
range destinations, verification snapshot and bounded reorder buffer.

### Attempts and cancellation

One endpoint shares its connection pool and additive increase /
multiplicative decrease budget across bound objects. A 401 or 403 can
request one new URL per request within the existing attempt and timeout
limits. Reauthorize only the same origin and absolute path, retaining
the original ETag and version. Keep query strings private. Per-attempt
observations report count, concurrency, current limit, duration and
outcome. Callbacks run after admission is released and may run on
different threads. A thrown observation aborts that request. Cancellation
and malformed responses have no ordinary transport retry. Only a
verified new key resets the reconstruction watchdog. Permanent failure
of the stream or staging sink never installs a target.

### Verified progress

The successful range result records the elapsed time to the first
verified key and the longest wait for a new key. The monotonic clock
starts on entry to the range reader for that window. Count the initial
wait and then each interval between consecutive first verifications
of distinct keys. The clock is sampled under the same lock as the
watchdog reset. A verified seed counts. A retry, duplicated occurrence
or second verification of the same key does not start a new interval.
An empty window reports zero. The reader keeps the existing bounded
key set and three scalar durations.

The manifest summary reports the first window's initial wait and the
largest wait in any window. Windows are admitted separately. There is
no cross-window clock. Metadata pinning, manifest planning, final sink
drain and full-file verification can take additional time. Time to a
verified key is distinct from time to first output. A failed operation
returns no success summary. Measure timeout and cancellation separately
at the caller, including any wait after the last verified key.
