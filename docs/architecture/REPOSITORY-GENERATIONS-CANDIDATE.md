# Repository generations and local publication

Refs #11, #145, #139 and #146. This is the private filesystem candidate
for [RFC-0001 §12](RFC-0001-target-architecture-2026.md#12-repository-architecture).
It adds an explicit commit point above [Pack v1 Fixed24](PACK-V1-CANDIDATE.md)
and [direct GlobalIndex A](GLOBAL-INDEX-V1-CANDIDATE.md). Both byte formats
are unchanged. The public Repository API and format freeze remain deferred.

## One visible state

A reader takes one snapshot of a named ref. The ref binds an immutable
generation, which pins **both** the retained membership and its exact
index projection. The reader never advances a live view by rereading the
ref. Publication moves one name. There is no second pointer to keep in sync.

```text
ref-main.head
  └── <GenerationId>.gen ── previous GenerationId, when present
        ├── <RootId>.root
        │     ├── <PackId>.pack         verified by PackDigest
        │     └── <sha256>.csm          verified by digest, suite and ManifestId
        └── idx-<space>/<CatalogId>.gic
              └── <SegmentId>.gix       in the same index directory
```

The root defines the complete retained set for this append-only candidate.
It can contain extra packs unrelated to a given manifest. All their frames
are active. A command receives exact additions from `PackIngestResult.Packs`
and explicit CSM paths. Directory enumeration, temporary files, loose packs,
a database and the standalone lab's `index.head` have no authority here.
Identical pack descriptors can be reused. Reusing an active PackId with
different metadata fails. The owner must reserve pack identities across
history and never overwrite an installed pack.

Membership is separate from index placement. Compaction and rebuild reuse
the identical RootId. A rebuild needs a valid generation and root plus the
exact retained objects. It even works with the whole derived directory
missing. Losing a root, a pack or a manifest requires recovery of that
object. A missing ref cannot be recovered by guessing which file is newest.

## Canonical bytes

All offsets below are half-open. Integers are unsigned little-endian. Counts
must fit Int32 and sizes and sequence numbers must fit Int64. Identifiers
are the original 32 bytes. Sorting compares bytes lexicographically as
unsigned values. HashSuite codes follow Pack v1, 1 for BLAKE3-256 v1 and
2 for SHA-256 v1.

Every object starts with 8 ASCII magic bytes, version 1 (u16 at 8) and the
header size (u16 at 10). All unassigned fields and padding are zero. The
final 32 bytes are SHA-256 of every preceding byte, including magic. RootId
and GenerationId are these digests, stored as lowercase hexadecimal in
filenames. Verify the digest against **both** the footer and the caller's
pin. The ref itself has no external content pin. Its checksum and name
binding cannot protect against deliberate rollback by the storage owner.
Reject unsupported versions, flags, suites, inconsistent counts, truncation,
trailing bytes or a changed extent. Validate limits before allocating
variable-size bodies.

### Retained root

`CSROOT01` has a 64-byte header with pack count P at 16..20 and manifest
count M at 20..24. Zero is legal for either. The exact length including the
footer is `96 + 80P + 76M` bytes. P pack rows precede M manifest rows.

| Row bytes | Pack | Manifest |
|---|---|---|
| 0..2 | suite | suite |
| 2..4 | zero | zero |
| 4..36 | PackId | ManifestId |
| 36..68 | PackDigest over the whole pack | SHA-256 of the entire CSM |
| 68..76 | physical byte length | nonzero physical byte length |
| 76..80 | positive frame count | absent |

Pack order is strictly ascending by PackId across suites. Manifest order
is strictly ascending by numeric suite then ManifestId. A new representation
with an equivalent logical manifest, such as a changed BIDX, preserves the
first accepted physical pin. A losing writer retains its other additions.
This digest of exact CSM bytes is distinct from the CSM FileDigest.
No logical identifier is derived from a location, encoding or filename.

### Generation and ref

| Header bytes | `CSREPG01` generation | `CSREF001` named ref |
|---|---|---|
| 10..12 | 160 | 96 |
| 12..14 | 0 at genesis, 1 otherwise | 0 |
| 16..24 | sequence, starting at 1 | matching sequence |
| 32..64 | parent GenerationId or zero at genesis | SHA-256 of the ASCII name |
| 64..96 | RootId | GenerationId |
| 96..128 | GlobalIndex CatalogId | absent |
| 128..160 | opaque index directory identifier | absent |
| Total including footer | 192 B | 128 B |

Ref names match `[a-z][a-z0-9-]{0,47}` in full. A successor has precisely
the expected parent pin and the next sequence. Genesis and rebuild select
a fresh random 256-bit index directory identifier. Other publications share
the parent's directory so healthy segments retain their exact addresses.
Generation pins can differ on independent rebuilds of the same membership.
Only the generation parent chain establishes publication history. A GIC
parent can describe an intermediate index operation within a single commit.

## Writer protocol

[RepositoryStore](../../src/ChunkShift.Repository/Catalogs/RepositoryStore.cs)
accepts a named ref and the full expected head, or absence at genesis.
The local owner supplies a pre-existing, private directory with stable
ancestors. All participants must respect immutable objects, permanent
per-ref lock files and atomic same-directory rename. Concurrent deletion,
link substitution, hostile rollback and arbitrary writers bypassing the
protocol are outside the model.

1. Seal and install packs with the Pack v1 installer. Bound the union with
   retained membership. Synchronize new pack files and their directory.
2. Fully verify each new pack against its descriptor. Externally sort
   self-index entries into immutable direct A segments. Persist GIX and
   GIC files, then flush the index directory and its parent. Bound L0
   fan-in and concurrent image bytes. Merge metadata when an additional
   delta would exhaust capacity.
3. Stage and verify new CSM files, flush and install them. Build the sorted
   union with the retained root. Install and flush the new root if needed.
4. Write, flush, install and reopen the immutable generation. Flush the
   containing directory. Stage, flush and reread the proposed ref.
5. Before replacing the ref, reopen the candidate by pin and validate
   every segment. Check membership, physical order, counts, coverage and
   descriptor agreement. Check all retained file extents. Resolve new
   manifests in bounded batches and rehash incoming packs plus the packs
   these manifests use. A rebuild rechecks every retained manifest and
   pack. Unchanged data inherits the accepted parent's immutable pins.
6. Acquire the short per-ref lock and compare the current head with the
   expected head. Honor cancellation once more. Replace the ref atomically,
   synchronize the directory, read back the exact head, then release the
   lock. Readers need no lock. No payload processing runs inside this lock.

[PublicationFiles](../../src/ChunkShift.Repository/Catalogs/PublicationFiles.cs)
uses exclusive staging files and create-only installation of immutable
objects. Validate pre-existing winners. Linux uses checked `fsync`,
`renameat2` with `RENAME_NOREPLACE` for immutable names and flags 0 for
the ref, plus nonblocking exclusive `flock` on `ref-<name>.lock`.
Windows x64 uses exclusive sharing for the lock, same-directory moves and
the existing native directory barrier. Failure of a required operation
stops publication. A failed attempt can leave unreachable objects. Never
clean up a possible winner by name.

| Event | Outcome |
|---|---|
| Invalid object, cancellation or failure before replacement | The writer leaves the previous ref intact. |
| Lock busy | Bounded retry with backoff. Other names remain independent. |
| Parent changed | Reload and check ancestry, remove exact additions already present and stage on the winning root. Reuse a built delta only for the identical remaining set in the same index directory. Recompute maintenance on the winning view. |
| Missing or unproven successor, or exhausted attempts | Return conflict. Do not overwrite or reset the ref. |
| Already satisfied | Validate the current view, recheck the ref and return its pin without writing a successor. |
| Replacement attempted and acknowledgement failed | Return `PublicationUnknownException` with the candidate pin. Do not retry blindly. Cancellation after the commit point cannot turn acceptance into cancellation. |
| Successful readback | Return the accepted generation even if another writer advances immediately. |

`Reconcile` checks the named ref and its bounded digest-linked history.
`Current` and `Historical` confirm acceptance. `Unknown` leaves the
outcome unresolved. Missing or corrupt required metadata surfaces as an
error. The existence of a candidate file proves nothing about visibility.
A historical success only establishes lineage. Confirm physical readability
separately. This protocol targets cooperative local processes. File and
directory barriers alone do not qualify power-loss durability.

## Pinned reads, verification and repair

[RepositoryReadView](../../src/ChunkShift.Repository/Catalogs/RepositoryReadView.cs)
is a single-consumer view. It checks the GIC count against the root and
binds each point or sorted batch hit to the complete retained descriptor.
The logical key is still `(HashSuiteId, ChunkId)`. A exposes sparse
alternates in its existing deterministic order. The convenience read tries
the first location and fails on error. Locality selection and retries
across copies remain caller policy. Discard streamed batch results if the
call fails.

- A reusable reader owns one open file and one full Pack v1 verification
  under a specific generation, PackId, PackDigest, suite, extent and frame
  count. It accepts only the exact corresponding Fixed24 frame. Each read
  checks the expected logical length, stored frame integrity, decoding and
  logical digest. A failed operation closes the reader. A new open verifies
  the new handle. An old reader can finish on the object it originally
  opened. There is no process-wide trusted-key set or persistent cache.
- New manifests undergo complete CSM verification. Sort at most 4,096 chunk
  requests at a time, collapse repeats and resolve through `BatchLocate`.
  Require exact lengths, all keys and the pinned final manifest identity.
  Logical duplicates in different batches are checked against the same
  physical projection.
- Structural admission checks the entire index, including inherited GIX
  files. It relies on the parent and on verified builders for logical
  correspondence. It does not decode all inherited payloads on every
  commit. Use `VerifyAsync` for a full scrub. It reopens the original
  pinned metadata even after cached lookups, verifies all packs and CSMs,
  and compares the full index projection to pack truth. Both streams
  contribute canonical 92-byte physical rows in PackId and ordinal order
  to SHA-256. The index side uses bounded external sorting. This detects a
  false logical mapping even when counts and all metadata checksums agree.
- Compaction reads index metadata and checks retained file lengths. It
  merges L0 with only intersecting L1 ranges and preserves unrelated
  segment pins. It never rewrites pack payloads. The final validation
  pass can read more index bytes than the selected merge.
- Rebuild walks exactly the root's pack rows and verifies and sorts the
  self-indexes into a fresh namespace. A damaged GIX at its usual digest
  name cannot obstruct repair. No existing object is overwritten. A prior
  view with missing data is still damaged. Recovery publishes a **new**
  complete view. Existing healthy pins remain usable.

## Admission of small additions

Every attempt opens the candidate through its generation, root and GIC
pins. A fresh writer proves coverage across the entire index. For each
retained pack it checks the exact descriptor, frame count, ordinal order,
contiguous offsets, decoded length and final physical extent. It consumes
ordered frames directly. At the first inversion it can reserve a slice of
a bounded table for the whole pack. Each entry holds the offset, stored
length and raw length. Offset zero marks an absent row since even an empty
frame starts after the pack header. Reject repeated ordinals and replay
the deferred suffix in ordinal order through the same checks. A pack that
does not fit uses the existing bounded sorter. Capacity only decreases
during a pass. Setting `MaxAdmissionMapBytes` to zero disables the table.

A writer retains one in-memory receipt for the exact accepted head and
its decoded byte total. It records the receipt after acknowledgement, or
after validating an already satisfied publication and rechecking the
named ref. Readers, loose files, failed attempts and uncertain outcomes
cannot produce one. Races can evict a usable receipt. A rebase checks the
current parent again. No segment images survive in the receipt.

An append may inherit the parent's coverage proof only under the same
writer's limits, with a matching nonempty parent and the following checks.

1. Reopen the parent by pin. Require the exact ordered parent slot suffix
   including levels and segment descriptors, with only L0 slots in front.
   Require every old pack descriptor in the strictly ordered new root.
2. Prove complete physical coverage of the new slots against the additional
   packs. Reject any old PackId there. Add the decoded byte total to the
   parent's total under the same limit. The full root still enforces the
   pack, physical byte and location budgets.
3. Probe every changed key and the first key of **each** slot together in
   sorted order on a fresh direct A view. The normal merge checks logical
   lengths and the combined copy limit across all levels. Require every
   probe to resolve and every active GIX to open through full pinned
   digest and structural verification, even for disjoint ranges.
4. Apply the same file extent, incoming pack, CSM dependency, cancellation
   and conditional replacement checks as on a full pass.

Only the previous cross-segment coverage work is reusable. The writer
still reads all active GIX bytes. Missing receipts, larger additions and
layout changes take the full path, as do compaction and rebuild. A failed
integrity check aborts publication. A full scrub always compares against
the retained pack data independently of this receipt.

## Budgets and scale boundary

These are local defaults. Counts and byte limits apply independently.

| Resource | Limit |
|---|---:|
| Serialized root | 32 MiB |
| Packs and physical locations | 262,144 and 1,500,000,000 |
| Manifests, one file, retained total | 65,536, 1 GiB, 256 GiB |
| Ancestor walk including current generation | 4,096 generations |
| Attempts including initial attempt | 8 by default, configurable from 1 to 64 |
| Segment images per view | 256 MiB |
| Admission extent array payload per pass | 16 MiB, at most 1,048,576 entries |
| Eligibility for inherited coverage | At most 4,096 added physical locations and 65,536 active slots |
| Physical and decoded pack bytes | 128 TiB each |
| Sort buffer, fan-in, live scratch | 65,536 rows, 16 inputs, 256 GiB |

The [A limits](GLOBAL-INDEX-V1-CANDIDATE.md#local-selection-and-limits)
and Pack limits apply as well. A root holds its bounded byte image and
decoded arrays. Admission, rebase and sorting can also hold descriptor
maps, input and output roots, and one pack verification at a time.
The admission table and sorter can be live together. Inherited coverage
uses at most 69,632 probe keys before deduplication. Only the proposed
delta requires a separate coverage pass.
Concurrent readers and a scrub's fresh verification view have separate
image budgets. Total process RSS can exceed any individual budget.
Peak disk planning must include staging, spill runs, retained generations,
unreferenced attempts and both namespaces during repair. No collector
runs in this layer.

The [#145 scale evidence](../research/results/REPO-INDEX-006-EVIDENCE-20261231-001.md)
records the direct index at 1M, 10M and 100M synthetic rows with actual
segment files, open times, page faults, point and batch reads, compaction
and rebuild. The 100M index occupied 6,201,941,696 B with 593.48 MiB peak
worker RSS. The original 1B **projection** spans 62,019,416,096 to
100,000,416,096 B with no extra copies. High pack fan-out can exceed the
72 B/key placement target. At 250,000 packs the additional root costs
20,000,096 B before manifests, plus 76 B per manifest. A generation costs
192 B and the single live ref 128 B. Reusing an identical root avoids
another root file.

The [small-append study](../research/results/REPO-PUBLISH-001-EVIDENCE-20270101-001.md)
measures local publication through 1,064,000 physical locations. It
distinguishes fresh and repeated writes, including the cost of checking
all active segment bytes and retained paths. Publication latency,
temporary space and RSS at 100M or 1B remain unmeasured. The study does
not qualify production scale or durability.

## Reproduction and review

Use the [lab instructions](../../tools/repository-pack-lab/README.md#local-repository-generations)
with the pinned-version SDK and Python 3.14. The
[tests](../../tests/ChunkShift.Repository.Tests/Catalogs) cover canonical
bytes, resealed malformed input, resource ceilings, both suites, alternate
locations, manifest representation changes, pinned readers, deterministic
writer interleavings, cancellation, recovery and corrupt warm caches.

The [independent process probe](../../tools/repository-pack-lab/v1_repository_process.py)
writes a Python genesis for the C# scrub and decodes C# output. It includes
ten publication termination points including CSM installation, three
compaction cuts, competing writers, a pinned process reader, reconciliation
after a failed report, damaged or missing GIX, missing GIC, orphan exclusion
and refusal to drop a missing pack. The optional contention run submits
six appends, a rebuild, a compaction and a pinned read from one parent.
Each accepted generation must remain in the named history. The final
projection must preserve all eight packs and 16 locations, even if a
winning rebuild makes compaction redundant.

The optional fixed #144 corpus exercises
128 packs with 64,000 locations, then 144 packs with 68,000 locations.
The independent decoder checks every retained frame in all four generations.
Append, compaction and rebuild of the two combined profiles preserve RootId
`a5394baf247164f46b2801053d113a24f44c7e713bc12f04f9d00b679a98e5a0`.

The [NativeAOT probe](../../tools/repository-native-aot-probe/Candidate.cs)
adds append, compaction, rebuild and pinned-reader checks for both suites
inside the existing CRC cases. The local run covers Linux x64, including a
second process probe with runtime file sharing locks disabled to exercise
the explicit lock. Independent Windows and Linux arm64 qualification,
host crashes, remote storage semantics, payload reclamation and public API
design require their own gates.
