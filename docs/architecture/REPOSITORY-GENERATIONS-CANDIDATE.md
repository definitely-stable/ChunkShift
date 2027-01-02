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
are active. Explicit placement takes exact pack additions and CSM paths.
[Ordinary ingest](REPOSITORY-INGEST-CONVERGENCE-133.md) selects missing
logical objects from the completed batch on each basis before staging the
same generation update. Directory enumeration, temporary files, loose packs,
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
pins. A fresh writer proves coverage across the entire index. During a
sorted walk a layer may emit its keys and all their copies up to the
next competing layer's first key, exclusively. It stops at each segment
boundary. Equal keys still go through the complete merge, including
cross-layer duplicate, length and copy checks.

For each retained pack, check the exact descriptor, frame count, ordinal
order, contiguous offsets, decoded length and final physical extent.
Charge raw lengths once on input, regardless of physical ordering.
Consume ordered frames immediately. At the first inversion, a pack of at
most UInt32.MaxValue bytes can reserve a table slice for all its frames.
Each 8-byte entry holds a checked UInt32 offset and stored length.
Offset zero marks a missing row since even a zero-length frame starts
after the pack header. Reject repeated ordinals and replay the deferred
suffix in ordinal order with Int64 arithmetic. A larger pack or a pack
that does not fit uses the existing full-width bounded sorter. Capacity
only decreases during a pass. A zero `MaxAdmissionMapBytes` disables the
table. These choices do not constrain the on-disk offset.

A writer retains one receipt for the exact accepted generation and its
decoded byte total. It records the receipt after acknowledgement, or
after validating an already satisfied publication and rechecking the
named ref. Readers, loose files, failed attempts and uncertain outcomes
cannot produce one. Races can evict a usable receipt. A rebase binds
the current predecessor again and discards any earlier L0 folding plan.
No segment images survive in the receipt.

An append may inherit coverage only with the same policy instance and
index namespace, a matching nonempty parent and the following checks.

1. Reopen the parent by pin. Require the exact ordered suffix including
   levels and segment descriptors, with only L0 slots in front. Require
   every old pack descriptor in the strictly ordered new root. A bounded
   L0 replacement must also pass the physical comparison below.
2. Prove complete physical coverage of the incoming slots against the
   additional packs. Reject any old PackId there. Add the decoded byte
   total to the parent's total under the same limit. The full root still
   enforces pack count, physical byte and location budgets.
3. Probe each changed key and the first key of **each** slot together in
   sorted order on a fresh direct A view. Require all answers and exactly
   one window open per active slot on this pass. The normal merge checks
   logical lengths and combined copy limits across all levels.
4. Every window checks header, exact dimensions, length, footer and SHA-256
   over the full typed prefix against the expected pin. Only after these
   checks can a matching descriptor in the exact admitted suffix inherit
   its previous deterministic structural validation. Parse every new
   segment, including a replacement L0, in full. Retained files outside
   the incoming key ranges undergo the same byte authentication.
5. Apply the same file extent, incoming pack, CSM dependency, cancellation
   and conditional replacement checks as on a full pass.

An unproven predecessor, large addition, regular compaction, rebuild or
other layout change requires full admission. Integrity errors abort
publication. A full scrub always opens a new view and compares the
entire physical projection against pack truth.

### Automatic L0 rotation

When the incoming slots would not all fit, first consider replacing
only the existing L0. This is possible for at least two same-suite L0
slots with an interval touching L1 and at most 4,096 old and 4,096 new
physical locations separately. Sort the old rows by logical key and
PackId. A single merged L0 and all incoming slots must fit the segment,
catalog and simultaneous view budgets. Otherwise use ordinary compaction.
A fold is attempted only before the first incoming slot is installed
in the overlay. It cannot loop or relax a limit.

Retain the complete stable suffix and publish the incoming slots over
the intermediate folded GIC. After ref staging recheck the lineage and
reopen all removed L0 images and the replacement by pin. Compare the
exact physical set including pack descriptors, keys, ordinals, offsets,
lengths, CRC and encoding. Reject duplicate, missing or changed rows.
One pack may span L0 and L1, so a subset of slots need not contain a
complete pack. This check also applies to a fresh writer. A failed
physical comparison cannot fall back to structural checks.

Explicit compaction still merges L0 with intersecting L1 ranges. Folding
can defer that work and change the order of equivalent copies. It never
changes the root membership, creates a new physical copy or rewrites a
pack.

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
| Admission extent array payload per pass | 16 MiB, at most 2,097,152 entries |
| Automatic L0 fold | Up to 4,096 old and 4,096 added locations separately |
| Eligibility for inherited coverage | At most 4,096 added physical locations and 65,536 active slots |
| Physical and decoded pack bytes | 128 TiB each |
| Sort buffer, fan-in, live scratch | 65,536 rows, 16 inputs, 256 GiB |

The [A limits](GLOBAL-INDEX-V1-CANDIDATE.md#local-selection-and-limits)
and Pack limits apply as well. A root holds its bounded byte image and
decoded arrays. Admission, rebase and sorting can also hold descriptor
maps, input and output roots, and one pack verification at a time.
The admission table and sorter can be live together. Inherited coverage
uses at most 69,632 probe keys before deduplication. Only the proposed
delta requires a separate coverage pass. A fold builds at most 4,096
rows and their pack table, then uses a temporary set of at most 4,096
physical hits during verification.
Concurrent readers and a scrub's fresh verification view have separate
image budgets. Total process RSS can exceed any individual budget.
Peak disk planning must include staging, spill runs, retained generations,
unreferenced attempts and both namespaces during repair. Collection requires the separate
[managed retention protocol](REPOSITORY-COLLECTION-147.md).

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
all active segment bytes and retained paths. The
[follow-up](../research/results/REPO-PUBLISH-002-EVIDENCE-20270101-001.md)
measures first and subsequent writes through 2,200,000 starting locations,
plus two 32-append workloads followed by explicit compaction. Both
sequences improved overall, while some individual writes became slower.
An [allocation experiment](../research/results/REPO-PUBLISH-003-EVIDENCE-20270101-001.md)
kept the existing 65,536-row sort capacity after a smaller allocation
missed its time budget. Full-image reauthentication still scales with
active bytes. Publication latency, temporary space and RSS at 100M or 1B
remain unmeasured.

## Reproduction and review

Use the [lab instructions](../../tools/repository-pack-lab/README.md#local-repository-generations)
with the pinned-version SDK and Python 3.14. The
[tests](../../tests/ChunkShift.Repository.Tests/Catalogs) cover canonical
bytes, resealed malformed input, resource ceilings, both suites, alternate
locations, manifest representation changes, pinned readers, deterministic
writer interleavings, cancellation, recovery and corrupt warm caches.

The [independent process probe](../../tools/repository-pack-lab/v1_repository_process.py)
writes a Python genesis for the C# scrub and decodes C# output. It includes
fourteen publication termination points including CSM installation, three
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
the explicit lock. The [three-host restart check](REPOSITORY-GENERATION-QUALIFICATION-11.md#publication-failures-and-collection)
covers the small process fixture on Linux x64, Linux ARM64 and Windows
x64. Host crashes, remote storage semantics, payload reclamation and
public API design require their own gates.
