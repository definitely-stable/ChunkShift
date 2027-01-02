# Pinned remote metadata for reconstruction

This internal read path implements the metadata portion of #13 and #148.
It uses the read view in RFC-0001 §12.8, the existing generation and root
formats, CSM v1, direct GlobalIndex A and Pack v1 Fixed24. It introduces
no new repository object or public API.

## Trust and point of selection

The caller supplies a trusted `RepositoryHead` (generation ID and publication
sequence), a lowercase ref name and an HTTPS directory URL. HTTP is also
accepted on a literal loopback IP for local testing. The caller can require
a strong ref ETag. Both ref GETs then use `If-Match` and require exactly
that validator in the response. A validator constrains the transport.
The separately supplied head selects the expected bytes.

`RemoteMetadataCache.PinAsync` reads `ref-{name}.head` from the origin with
`Cache-Control: no-cache, no-store`. It checks the fixed length, stored
digest, name binding and exact expected head through `CatalogGeneration.ReadRef`.
It repeats this GET after verifying every dependency. A mismatch or failed
precondition aborts admission. No local ref or directory listing can select
a generation. An origin can replay the same old value if the caller itself
provides an old head. Callers must obtain their expectation through an
authenticated channel and enforce their own freshness policy. These reads
provide neither a distributed lease nor a guarantee that a publisher will
retain remote packs after the second check.

Under the exclusive admission gate a short-lived local `ref-pinned.head`
encodes the already checked head for `VerifiedRepositorySnapshot`. The
snapshot must select exactly that head. The file is removed before the
session is returned. A later branch move cannot advance a live session.
The generation's parent is history and is unnecessary for this restore.

## Immutable objects and validation

The origin serves the ordinary repository-relative names below. Both newly
received objects and recovered disk hits pass the corresponding reader.

| Object | Binding and admission |
| --- | --- |
| `{id}.gen` | Fixed extent, typed prefix digest and sequence via `CatalogGeneration.Open` |
| `{id}.root` | Exact RootId, canonical sorted membership, pack and CSM bounds via `RepositoryRoot.Open` |
| `idx-{space}/{id}.gic` | Generation-selected space and catalog, pinned level/segment descriptors via `IndexCatalog.Open` |
| `idx-{space}/{id}.gix` | Descriptor, SHA-256, full geometry, rows, order and physical bounds via `IndexSegment.OpenPinned` |
| `{digest}.csm` | SHA-256 over all stored bytes, CSM validation, exact suite, ManifestId and length from the root |

After admission of every index object, `RepositoryReadView.ValidateIndex`
walks the complete physical projection. It checks membership, ordinal
coverage and adjacency across segments. Two unrelated packs can have equal
frame counts. Matching counts alone cannot pass this stage. Each retained
manifest also goes through `CheckManifestAsync` to check every required key
and length with batched index queries. Corrupt cached data raises an error
without a silent network retry. After diagnosis an idle owner can explicitly
`Clear` the immutable cache and acquire a new pin.

`RemoteMetadataPin` opens `ManifestWindows` and `snapshot.BindRanges` for
each restore. The caller supplies the existing pack-endpoint binding.
Endpoints are selected only for real misses in batched lookup and must match
the pinned physical identity. The normal verified executor validates the
requested frames before exposing occurrences. Metadata admission does not
read pack bodies or establish a whole-pack digest from a range. A stream
can expose an already verified prefix. Full-file installation uses
`ManifestRestore.ToNewFileAsync` including strict profile verification.

### Bootstrapping pack requests

For ordinary immutable pack keys, create one `HttpRangeSource.ForRepository`
for the approved origin. Pass `pack => source.BindRepositoryPack(pack)`
to the pinned restore. The same optional read grant can sign each actual
request. Only the query of the exact key may change. The first useful
206 must include a strong ETag. Concurrent first responses must agree and
later requests within this binding carry `If-Match`. No HEAD, probe GET,
publisher-side table or per-key credentials are needed in advance.

The binding lasts for one PackId in one restore window. A later window
can receive a new transport validator for the same immutable bytes. The
catalog descriptor and per-frame length, CRC, decode and full logical
identity checks are mandatory in every window. A changing validator within
a binding is an error. For a validator known up front, use the existing
explicitly pinned endpoint. The [cold-read controls](../../tests/ChunkShift.Repository.Tests/Remote/ColdRangeTests.cs)
cover concurrent first requests and the boundary between two windows.

## Resource limits and ownership

One cache uses one private, initially empty local directory, or one it has
previously initialized. The caller owns stable ancestors, permissions and
exclusive write access. Use an ordinary local filesystem supporting exclusive
file sharing and same-filesystem rename. Untrusted processes with arbitrary
write access to that directory are outside this model. Root paths, unexpected
files and reparse points in the cache are rejected. The remote service never
supplies a filesystem path. Restore destinations belong outside the cache.
The cache directory and the parent of a file restore must be existing,
ordinary directories, including every ancestor. Symbolic links and other
reparse points in those paths are refused before creating the cache owner
file or starting a restore. The caller must supply non-aliased paths and
keep the namespace stable; this check does not resolve other filesystem
aliases (for example mount aliases or Windows short names) or protect
against concurrent namespace substitution.

| Limit | Default | Scope |
| --- | ---: | --- |
| `maxBytes` | 64 MiB | Immutable logical file lengths plus the current download reservation and 128 bytes reserved for the local selector |
| `maxFiles` | 1,024 | Immutable entries, including the slot reserved for an incoming object |
| `maxPins` | 2 | Live sessions and admissions including callers waiting for the lane |
| Request timeout | 30 s | One GET through its body, independently of caller cancellation |

The current implementation admits at most 1 GiB, 16,384 entries and 16
sessions per cache. The byte limit measures logical file extents. Filesystem
block rounding, directory metadata, the empty owner marker, caller output and
managed memory have separate costs. Startup inventory has an independent
hard bound of 16,384 files and at most one more index directory than that.
A smaller new quota permits eviction of inactive objects on reopen.
The policy also caps index and manifest counts and the index view.
Repository limits continue to apply to root materialization, in-memory
admission maps, the sort buffer and decoding. Admission disables external
sort spill. If validation would need extra scratch space, the pin fails.

Only one admission transfers metadata at a time. HTTP requires status 200,
a bounded positive `Content-Length`, no content coding, no transfer coding,
no partial body and exact lengths wherever descriptors supply them.
Redirects, cookies and decompression are disabled. The client requests
identity encoding and uses one 64 KiB copy buffer. `MetadataBytesDownloaded`
counts successful response body bytes, including both refs.
`ImmutableDownloads` and `CacheHits` count immutable objects per pin.
These counts exclude pack traffic, HTTP framing and any internal retry before
a response. This lane performs no per-chunk GET, HEAD or remote LIST.

Before writing, the owner charges the entire response against both limits,
evicting least recently used unpinned objects. New objects are checked in
`download.tmp` and moved into place without replacing an existing file.
Pinned entries cannot be evicted. Two pins can share entries and work
independently. Each pin admits one active restore. Closing a busy pin,
clearing a busy cache or disposing a cache with live pins or pending admissions
fails immediately. Release the readers first. The cache's immutable files
and zero-length owner marker survive normal disposal for future sessions.

## Interruption and scope

Cancellation and ordinary failures remove owned staging files and release
provisional pins. Already verified immutable objects can remain available.
After a crash the next exclusive owner discards `download.tmp` and
`ref-pinned.head` before use. Files left by an interrupted rename have no
authority. All hits are reopened and verified again. Missing immutable
objects can be fetched on the next admission. A malformed or changed hit
fails closed. This disposable cache needs no publication durability barrier.

The ordinary `PinAsync` path downloads the **entire metadata closure of one selected
generation**, including every CSM and A segment. Even warm opens reread
local metadata for integrity. A closure larger than the configured quotas,
or one that cannot fit alongside live pins, fails. This design does not
qualify billion-key remote indexes. The [publication contract](REPOSITORY-REMOTE-PUBLICATION-13.md)
describes the optional query grant shared with metadata downloads, the
conditional ref transition and the stronger requirements for writes.
Hosted S3-compatible and R2 qualification and the full measurement matrix
remain separate M7 work.

## One exact range after verified publication

A cooperating publisher may retain its in-process `RemotePublication`
result and call `PinRangeAsync` for one CSM ordinal, byte offset and
length. This operation is explicit. Failure of full admission never
switches to a partial check. Independent readers without the original
receipt must still pass full admission. The receipt is ephemeral and
has no wire encoding.

* Only a successful remote publication or a fully verified idempotent
  retry issues a receipt. It binds the approved base URI, ref name,
  generation, sequence and strong ref validator. Both reads of the ref
  require that exact validator and exact content. A retrieved ETag,
  cached generation, byte counters or manifest alone cannot issue it.
  The same trusted process must retain the result, respect its freshness
  policy and keep the deployment's retention guarantee in effect.
* The publisher records total decoded bytes, the largest decoded pack,
  maximum raw and stored frame sizes and the largest number of copies of
  a single key. These come from its full scrub of all physical rows and
  payloads. The range reader checks its own limits against these bounds
  before any HTTP transfer. It also checks the count and aggregate
  serialized sizes of the complete immutable inventory against that
  receipt, subtracting lengths from the verified byte budget.
* Recheck the entire generation, root, GIC and requested CSM. Use
  `ManifestWindows` to enumerate the exact logical requirements. In
  each window sort and deduplicate the keys. For **every** layer,
  acquire each intersecting full segment at most once per admission.
  Use the catalog's inclusive key ranges and exact hash suite. Load
  overlapping L0 slots too. Check the full GIX identity, structure and
  all PackTable descriptors against the root. Recheck positive coverage
  and lengths with the ordinary direct A `BatchLocate` before returning
  a pin. No remote pack data is read during this step.
* Keep the verified metadata pinned for that exact range. A request for
  another manifest, a smaller range or a shifted boundary requires a
  separate pin. The normal reconstruction path still verifies frames
  before delivering any of their bytes. Whole staged files also receive
  the strict content-boundary check before installation.
* Presence and freshness of **unrequested** remote objects are unknown.
  This pin cannot certify absence, validate an entire generation for
  recovery, authorize a writer, or supply deletion evidence. Use the
  full closure checks for those operations wherever they apply.

The cache charges all downloaded objects and reserved staging space
against the existing byte and file quotas. The root and catalog can
describe more objects than the file quota. Their complete representations
must fit. The full root and catalog limits, including manifest inventory
and segment counts from the caller's repository policy, still apply.
A selected CSM has to fit in full, even with BIDX. Readers can fail if
the requested keys span too many distinct segments or other live pins
prevent eviction. The partial result grants no access after a failure.

Disk quotas do not bound process RSS. In addition to root, catalog and
manifest validation, range planning keeps one flag per slot and the
current window's keys and lengths. Checking a new segment temporarily
requires its full image and validation scratch. During restore a pin can
have an admission view and a reconstruction reader, each with its own
bounded index windows. The per-view image limit is the smaller of the
configured view budget and cache byte limit. Bound concurrency and
account separately for the metadata admission lane, each reader and
its transfer, decode and output buffers.
