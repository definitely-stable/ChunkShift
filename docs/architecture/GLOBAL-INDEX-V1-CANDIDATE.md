# Repository GlobalIndex v1 · direct locations

Refs #145, #144, #11. **Private candidate, freeze DEFER.** This document specifies
the bytes produced by [Indexes](../../src/ChunkShift.Repository/Indexes) for
the direct A baseline. It adds no public Repository surface. [Pack v1 Fixed24](PACK-V1-CANDIDATE.md),
chunk identities, manifests and pack identities are unchanged.

See the [internal qualification](REPOSITORY-GLOBAL-INDEX-QUALIFICATION-145.md)
for the acceptance criteria, measured limits and remaining comparisons.

## Trust and use

Immutable packs and a trusted selection of retained objects are the recovery
inputs. An index is disposable. Take the catalog pin from a trusted snapshot,
or construct a fresh generation from the explicit pack set. Never infer the
active set from object names, directory order, LIST or a local cache. Missing,
corrupt and unsupported objects fail the operation. Rebuild under a new private
directory if an existing object at its content address is corrupt. Keep the
old objects while readers can still hold their pins.

An exact hit is a candidate for reading. At the point of use check the
descriptor against the retained pack, verify the frame and logical key and
check the expected logical length. Structural validation alone cannot prove
that a correctly resealed, untrusted key points to the right payload.
Use IndexSource.Expected whenever the root supplies trusted descriptors.
The repository must prevent PackId reuse across history. A rebuild detects
collisions within the retained set without walking lost or retired generations.
Checksums and a local pointer confer no authority. A catalog of the wrong
retained set cannot authorize deletion or manufacture repository membership.

## Binary conventions

All integers are unsigned little-endian. Ranges are half-open. All magic
values are eight ASCII bytes. Hashes and opaque identifiers use the original
32 bytes, compared in unsigned lexicographic byte order. The suite codes
match Pack v1, 1 for BLAKE3-256 v1 and 2 for SHA-256 v1. A segment holds
one suite. Its keys, pack descriptors and every frame inherit that suite.
Global order is the numeric suite code followed by the full ChunkId.

A segment or generation is exactly a 64-byte header, the specified arrays,
then a 32-byte SHA-256 of every preceding byte, including magic and version.
This digest is also SegmentId or CatalogId. Compare both the stored and
computed digests to the external pin. Private files use 64 lowercase hex
digits and `.gix` or `.gic` respectively. No extension bytes, padding between
columns or unrecognized bits are allowed. Reject unsupported fields, count
or position overflow, trailing data and nonzero reserved bytes. Check
physical length and caller limits before allocating the body.

### Segment

| Bytes | Field |
|---|---|
| 0..8 | `CSGIDX01` |
| 8..10, 10..12 | version 1, header size 64 |
| 12..14, 14..16 | suite, zero flags |
| 16..20, 20..24, 24..28 | distinct keys N, extra locations C, pack descriptors P |
| 28..64 | zero |

Let L = N + C. N and P are positive. P ≤ L ≤ N × P. Columns follow in
this exact order. The first N rows of each location column are primaries
in key order. The final C rows are extras in parent order.

| Column | Elements | Invariant |
|---|---:|---|
| ChunkId | N × 32 bytes | strictly increasing |
| extra parent | C × u32 | nondecreasing, zero-based index into keys |
| PackOrdinal | L × u32 | zero-based index into this segment's table |
| FrameOrdinal | L × u32 | physical Fixed24 row in the referenced pack |
| offset | L × u64 | absolute byte position in the pack |
| raw length | L × u32 | same for all representations of a key |
| stored length | L × u32 | bound the entire extent before use |
| CRC32C | L × u32 | copied from the verified frame |
| encoding | L × u16 | 0 Raw, 1 ZstdSingleChunk |
| pack table | P × 76 bytes | strictly increasing by PackId, no unused rows |

Each table row is PackId[32], PackDigest[32], physical byte length u64,
frame count u32. PackDigest retains Pack v1 semantics. Within one key,
the primary followed by its extras must have strictly increasing PackOrdinal.
Raw requires equal lengths. Zstd requires a nonempty stored frame. Every
ordinal is in range and may occur once per pack in a segment. A pack can
span ranges. In physical order, known consecutive frames abut, sparse gaps
must fit the missing frames, and the first and final pack frames meet the
Pack v1 payload boundaries whenever present. A complete admitted generation
must account for every ordinal of each participating pack exactly once
after collapsing identical physical hits, with contiguous offsets from byte
64 through the start of the directory.

Total segment bytes = **96 + 62N + 34C + 76P**. An alternate adds a
four-byte parent plus a 30-byte location. No key or PackId is repeated in
the alternate. PackIds can recur in other segments' tables. Include every
occurrence in space accounting, especially for high pack fan-out.

### Catalog generation

| Bytes | Field |
|---|---|
| 0..8 | `CSIGEN01` |
| 8..10, 10..12 | version 1, header size 64 |
| 12..14 | flags, bit 0 means parent present |
| 14..16 | zero |
| 16..20 | slot count S |
| 20..32 | zero |
| 32..64 | parent CatalogId if present, otherwise zero |

S can be zero. Every 112-byte slot is a level u16, suite u16, N u32,
C u32, P u32, first key[32], last key[32], SegmentId[32]. First and last
are inclusive. Equality requires exactly one key. Reject repeated SegmentIds.
All projections must match opened segments exactly. Total bytes = **96 + 112S**.
The parent records the proposed predecessor. Lookup reads the complete
active set in this generation without traversing ancestry.

L0 entries precede stable levels, newest group first, and may overlap.
Stable levels increase from L1. Within each, sort by suite then first key,
with disjoint ranges. A point consults at most the bounded L0 set plus one
segment per stable level. Each single-consumer view holds a pinned catalog
and at most one authenticated image per layer. Separate readers use separate
views. An open verifies the entire segment. The baseline uses buffered
private images, with no mmap or unverified partial reads.

Without a spare cache, the layer may overwrite its evicted private storage
when the next image fits. Count the entire retained capacity against the
view, including any unused suffix. Limit all reads, digest checks and the
footer to the exact file length. Invalidate the slot first. Check length and
header dimensions against the pinned projection before allocating or
refilling. Only install the new slot after a complete read, SHA-256 against
the footer and catalog pin, structural validation and exact descriptor
comparison. No lookup exposes an image reference. A failed transition
leaves no readable partial image. Retained LRU images never lend storage.

A caller expecting repeated windows may opt into `reuseImages`. After
reserving the maximum active image for each layer, the view may keep
verified inactive images in an LRU up to the remaining byte budget.
If the entire generation fits, charge each distinct slot once instead.
An active slot is never in the LRU and each cached window has its exact
logical size. A short last range can then retain a larger predecessor.
Slots have meaning only within that pinned view. An image hit can survive
loss of its backing file. A fresh reader and full admission always start
from the store. Under pressure, skip admission of a departing image if
eviction would discard a later range of the same layer that has a query
in the remaining sorted batch. This lower-bound check never authorizes
a hit. Recovery, admission and compaction leave this option off.

The [E2 experiment](../../tools/repository-pack-lab/V1-SECTIONS.md)
can also supply exact pinned GIX images from bounded ranges of a single
file. Its envelope is private lab input. Readers never infer it from a
GIC, traverse it from a head or use it to bypass full admission.
An optional [range reader](../../tools/repository-pack-lab/V1-RANGES.md)
can stream consecutive needed E2 sections through one bounded response
on a miss. Stop at an unrequested section, a verified spare, or the
configured byte or count cap. Each child still requires its own pinned
length, digest and structural checks. Release the response on failure
or cancellation. The owner must keep the file open and query memory
unchanged throughout the batch. The direct A reader remains the default.

The [loopback HTTP trial](../../tools/repository-pack-lab/V1-HTTP.md) uses
this same range plan and verification path with bounded parallel downloads.
Only the lab stages a wave of responses before ordered consumption. Its
strong ETag keeps retries on the same representation. Every resumed image
still requires the independent catalog pin and complete GIX verification.

The [lifecycle experiment](../../tools/repository-pack-lab/V1-LIFECYCLE.md)
builds the same catalog and segment bytes directly from verified packs.
E2 can hold one nonempty, single-suite L1 with up to 4,096 sections of
at most 64 MiB each, 128 MiB total including the header and directory.
Use the tighter of these ceilings and the caller's limits. For compaction
combine the two pinned directories in memory under the usual L0 and L1
rules. Keep the same parent identity as the split layout. Merge selected
sections directly from the envelopes. No loose GIX or payload access is
needed. The writer spools new segments until it knows the directory,
charging their disk bytes together with live external sort runs. It
rereads each spooled image under its pin and rechecks every retained
section while copying it into the new immutable file. Admit the result
separately. This may rewrite many more bytes than installing changed GIX
files on A. The envelope never participates in head selection.

## Lookup and change

* Point lookup uses exact binary search. BatchLocate accepts sorted distinct
  keys, checks that precondition before emission, and streams hits with
  their input positions. The caller and its callback must leave the
  input span unchanged until the call returns. BatchLocate advances
  monotone cursors using a scan of up to 32 keys, exponential bracketing
  and lower bound for longer gaps. A missing
  key emits nothing. Each layer finds the end of its run inside an
  inclusive segment range and reuses the verified window. The cursor
  skips gaps before the next range. On a miss in a sparse layer it may
  skip queries strictly below the first unconsumed verified key. Equality
  stays eligible. The two query offsets per layer reset at every call.
  No later image opens speculatively.
* Keep the first matching row group until the other layers have been
  checked. When only one layer matches, its verified group is already
  distinct, length-consistent and bounded by the containing segment.
  A second matching layer triggers the full copy merge and combined
  limits before the first callback for that key. See the
  [locality and retirement checks](REPOSITORY-LOCALITY-146.md).
  Discard partial output on cancellation or any error.
* A sorted full walk may consume a contiguous run in a single segment
  strictly before the next competing layer's first key. Reconsider all
  layers at the segment boundary. Tied keys always use the full merge.
  New readers and scrubs validate each loaded image. Only the generation
  writer may [inherit structural validation](REPOSITORY-GENERATIONS-CANDIDATE.md#admission-of-small-additions)
  after authenticating the complete image against an admitted pin.
* Resolve L0 in catalog order, then stable levels ascending. Within each
  segment visit primary then extras. Collapse identical descriptor/frame
  pairs. Reject divergent metadata for one PackId or different raw lengths
  for one key. Preserve every distinct representation. Compaction may reorder
  copies. The reconstruction planner chooses according to current costs.
* Rebuild verifies every explicit finalized pack, including payloads, and
  checks optional trusted descriptors. It rejects duplicate PackIds and
  externally sorts by suite, key and PackId. Cut L1 segments at whole keys.
  Changing pack order, run sizes or merge fan-in leaves the result unchanged
  under the same segment limits, parent and inputs.
* An optional writer policy, `StableTargetBytes`, asks rebuild and
  compaction to cut before adding a complete key would exceed the goal.
  Charge the full local pack table. A single key may exceed the goal
  within all hard limits. The default has no extra cut. Staging additions
  for L0 can use the default writer to avoid exhausting the delta budget.
* Partition applies the same goal to existing stable ranges. Keep L0,
  single-key and already small slots. Fully verify each selected source,
  cut only inside its bounds, rebase alternate parents, densely renumber
  referenced packs in PackId order and copy every frame column. Seal and
  validate each child as a complete GIX. Identical slices keep the first
  priority in the catalog. No changed ranges means no new generation.
  Otherwise stage a child catalog for normal admission and conditional
  selection. The new directory is the ordinary pinned GIC. It can skip
  whole disjoint children at lookup. Each selected file is verified in
  full. This layout neither changes old files nor adds sub-file trust.
  More slots, repeated descriptors and peak space while both generations
  exist can outweigh first-read savings.
* AddDelta prepends new immutable slots to a specific parent, skipping
  already active segments with identical descriptors. Reject a repeated
  identifier with conflicting bounds, counts or suite during overlay,
  partitioning or merge. An entirely repeated addition returns that parent
  as a no-op. On conflict re-read the winner and re-evaluate additions,
  including whether the packs remain retained. Do not retry stale replacements
  blindly. Retire a pack through a replacement snapshot rebuilt from the
  surviving explicit set. Old pinned readers retain their view. There are
  no per-key tombstones, mutable timestamps or payload GC here.
* Compact merges L0 with only intersecting L1 ranges. Unrelated L1 ranges
  fence the output and retain their pins. Deeper levels remain unchanged.
  Collapse a newly formed segment already retained at another level. No pack
  needs to be opened or rewritten. The accounting reports selected input
  image bytes and newly installed segment bytes. Extra verification reads
  of reused objects, catalog I/O and staging are outside these counters.
  When appending small deltas, the generation writer can first
  [combine old L0 slots](REPOSITORY-GENERATIONS-CANDIDATE.md#automatic-l0-rotation)
  within a fixed row budget, retaining the entire stable suffix. This
  leaves the explicit compaction operation unchanged.

## Local selection and limits

The optional `index.head` contains exactly `CSIHED01`, the 32-byte
CatalogId and SHA-256 over those first 40 bytes. After a full structural
admission pass the writer checks the predecessor again under a process
gate and exclusive `index.lock` file. A missing head matches an absent
parent. Write each object to a private same-directory file, flush and close
it before renaming. Never replace immutable objects. Validate a pre-existing
winner. Only the pointer uses replacement. A false result means a busy
guard or stale parent. Re-read before retrying. Reconcile uncertain outcomes
by reading the head again. Readers ignore staging files and orphan objects.

This model assumes a private local directory, cooperative writers, working
file sharing locks and atomic rename. The [process probe](../../tools/repository-pack-lab/v1_index_process.py)
cuts execution before and after each of two segment renames, the generation
rename and head replacement. Power loss, directory durability, remote CAS,
concurrent deletion and authoritative root selection remain separate work.

Current defaults are local policy. Limit changes never widen the wire.

| Resource | Default |
|---|---:|
| per segment | 64 MiB, 1,000,000 locations, 262,144 pack rows |
| total distinct packs, catalog slots | 262,144 and 65,536 |
| L0 slots, highest stable level | 8 and 8 |
| copies of one key including primary | 1,024 |
| simultaneous segment images per view | 256 MiB |
| catalog rows including repeated physical rows | 1,500,000,000 |
| total physical and decoded pack bytes | 128 TiB each |
| sort buffer, fan-in, live scratch runs | 65,536 rows, 16, 65,536 |
| peak live scratch file bytes | 256 GiB |

An individual count must fit Int32, a position Int64, and materialized
images and frame lengths the runtime array bounds. Apply PackLimits too.
Charge each L0 image and the largest image per stable level before opening
a view. Ordered physical validation needs no permutation. On inversion
check all ordinals, then stably sort row numbers by frame followed by
pack. If the pack count plus the largest pack frame count fits both L
and 8,192 counters, use two histograms collected together. Otherwise
use varying little-endian bytes. The sorted walk checks every pack's own
ordinal bound, extent, encoding and adjacency. One scratch array shared by
all layers of a single-consumer operation needs at most 8L + min(4L, 32 KiB)
bytes for the largest segment visited, plus 1,024 stack bytes for radix
buckets. Release it on success, error or cancellation. These are live
payload bounds, separate from the image budget and cumulative allocation.
Refinement holds
one source, one output, O(P) remapping state and O(S) slot state. A
concurrent or existing installation can require a second output-sized
image for verification. A view also owns O(S) catalog
data and O(copies) merge state. A rebuild holds one verified pack, a
bounded output segment plus pending key, O(packs) descriptors, O(S)
slots, a sort buffer and bounded run state. Admission holds one cursor
per pack, accepting each contiguous ordinal prefix as it arrives. It
externally sorts remaining frames by PackId and ordinal to check exact
joins. Random frame order can require a second full sort.

Each private spill row is 92 bytes. A merge charges its output before
freeing inputs, holds one 512-row block per reader plus one output block,
and checks run counts and SHA-256 against in-memory pins. Scratch is
discardable and has no recovery authority. View byte limits bound live
images. They exclude caller queries, process/runtime overhead, transient
allocation and the OS cache. See [the scale protocol](../../tools/repository-pack-lab/V1-SEGMENTS.md)
for independent process budgets and accounting.

## Local operation and validation

The non-shipping lab exposes recovery from a caller-selected set and
structural validation of an explicitly pinned result. Use fresh private
directories. Capture the `catalog` field printed by the first command for
the second. Neither command changes the local pointer.

```sh
lab=tools/repository-pack-lab
dotnet build "$lab" -c Release
dll="$lab/bin/Release/net10.0/ChunkShift.Repository.PackLab.dll"
dotnet "$dll" index-rebuild "$directory" "$firstPack" "$secondPack"
dotnet "$dll" index-verify "$directory" "$catalog"
python3.14 -B "$lab/v1_segment_oracle.py" "$directory/$catalog.gic" "$firstPack" "$secondPack"
```

The example verifies the explicitly supplied pack files. Use the internal
IndexSource overload with expected descriptors to check trusted pins.
The process test uses `index-advance` only for the local index head.
For an independent E2 recovery supply a new directory, a positive
per-section location cap and a nonempty explicit set of final packs
of one suite. The command reopens the envelope under both pins, validates
complete coverage and reports the catalog, header pin, counts and bytes.
With identical cut limits and parent, compare the catalog to A.

```sh
dotnet "$dll" index-e2-rebuild "$freshDirectory" 1000000 "$secondPack" "$firstPack"
```

| Checkpoint | Evidence |
|---|---|
| Segment, catalog and exact lookup | [Repository tests](../../tests/ChunkShift.Repository.Tests/Indexes) and [independent decoder](../../tools/repository-pack-lab/v1_segment_oracle.py) |
| Concurrent writers, stale rebase and eight actual process exits | [Process test](../../tools/repository-pack-lab/v1_index_process.py) |
| Rebuild, compaction, 100M physical and 1B projected | [Run 001](../research/results/REPO-INDEX-006-EVIDENCE-20261231-001.md) |
| Distributed first batches, verified storage reuse and optional size targets | [Whole-object comparator and paired replays](../research/results/REPO-INDEX-002-EVIDENCE-20261231-001.md) |
| Dense batches, exact charging for fitting generations and verified E2 ranges | [Matched controls at five section targets](../research/results/REPO-INDEX-002-EVIDENCE-20261231-002.md) |
| Adjacent E2 responses, cache boundaries and modeled GET costs | [Trace replay and remote projections](../research/results/REPO-INDEX-002-EVIDENCE-20261231-003.md) |
| Loopback HTTP Range, bounded parallel reads, cancellation and retry | [HTTP evidence and limits](../research/results/REPO-INDEX-002-EVIDENCE-20261231-004.md) |
| Matched HTTP sessions, pinned directories and parallelism | [Connection and directory reuse](../research/results/REPO-INDEX-002-EVIDENCE-20261231-005.md) |
| Shared HTTP rate, both E2 schedules and local mixed batches | [Alternating trials](../research/results/REPO-INDEX-002-EVIDENCE-20261231-006.md) |
| Equivalent build, pack-only recovery and metadata-only merges | [Verified snapshots and scratch accounting](../research/results/REPO-INDEX-002-EVIDENCE-20261231-007.md) |
| Serial HTTP uploads and complete reads of the resulting metadata | [New and retained objects](../research/results/REPO-INDEX-002-EVIDENCE-20261231-008.md) |
| Repeated lookups and byte-bounded image retention | [Runs 002 and 003](../research/results/REPO-INDEX-006-EVIDENCE-20261231-002.md) |
| Trimmed native verification | [JIT and NativeAOT probe](../../tools/repository-native-aot-probe/Candidate.cs) |

Earlier local validation at `c79170c` built the Release solution without
warnings. All 613 Repository tests passed, including 32 index cases. A
separate run without hardware intrinsics passed 127 pack and index cases.
The lab passed 80 Python tests, 44 Fixed24 vectors and 3,797 cross-language
verdicts. The eight process exits and two-process race passed again.
The 12 normalized JIT and NativeAOT cases matched on Linux x64 using
SDK 10.0.405. Both suites and CRC choices exercised sorted spill,
two-segment recovery, selection, lookup and image reuse.

That reader also verified complete physical coverage of the original
200-image, 100M synthetic generation without changing its head. A fresh
rebuild of all three real profiles reproduced every segment and catalog
byte. These are correctness checks. The recorded timings still belong
to the revisions in each evidence record. Unrelated long-running solution
tests, additional operating systems, remote storage and power-loss tests
are outside this local screen.

Local first-read validation at `9d8c810` built the Release solution with
zero warnings. The Repository suite passed 625 cases including 44 index
tests. The portable Pack and Index subset passed 139 without hardware
intrinsics. Linux x64 JIT and NativeAOT matched all 12 normalized cases,
including a refill into larger storage. The lab passed 97 Python tests
with the retained replay checks, 44 unchanged Fixed24 vectors, 3,797
cross-language verdicts, eight process exits and the writer race. The
100M child passed complete coverage in run 001. Independent reconstruction
of all eight synthetic catalogs used the original pinned images. No
full-solution test sweep, device-cache eviction or remote trial was part
of this short first-read study.

## #145 review boundary

Direct A is ready for review as a private, rebuildable index. E2 remains a
delivery experiment for bounded stable data. Both use the same direct
locations. Choosing a request cap or connection count is a reader policy.
A directory cache is scoped to the pinned representation.

| Acceptance area | Implementation and evidence |
|---|---|
| Binary identity, interned pack references, fixed columns and sparse copies | The segment and catalog layouts above define the digests. A primary uses 62 B, each extra 34 B and each segment-local pack row 76 B. The independent decoder compares full physical locations. |
| Immutable bounded topology, exact point and batch lookup | L0 and non-overlapping stable ranges obey the limits above. Tests cover overlap, suite boundaries, alternate locations, missing keys and exact batch order. |
| Metadata-only compaction and rebuilding | Rebuild verifies complete packs and uses bounded external sorting. Compaction retains unrelated ranges without opening payloads. Run 009 checks every selected pack and the results of both merge shapes. |
| Generation selection and writer conflicts | The 72-byte local ref changes only after admission. The process probe tests eight abrupt exits, one winner from a shared parent and a successful rebase. |
| Physical scale, projection and budgets | The scale study wrote and verified 1M, 10M and 100M synthetic entries. At 100M it recorded 6,201,941,696 B and peak RSS of 593.48 MiB under a 1 GiB worker budget. Local placement stayed under 72 B/key through 10% extra copies in the 1M copy study. |

The permitted 1B **projection** ranges from 62,019,416,096 to
100,000,416,096 B for the two measured pack-table geometries with
zero copies. High fan-out can exceed 72 B/key. The physical 100M result
does not establish 1B RSS or latency. The [scale study](../research/results/REPO-INDEX-006-EVIDENCE-20261231-001.md)
gives the formula and placement assumptions.

The lifecycle revision passed a Release solution build with no warnings,
4,264 tests including 657 Repository cases and 171 portable Pack and Index
cases in a separate run. Linux x64 JIT and NativeAOT agreed in all 12
probe cases, including recovery and E2 compaction. The lab passed 154
Python tests, 44 unchanged Fixed24 vectors and 3,797 cross-language
verdicts. Fresh E2 rebuilds from 4k, 64k and 1M real locations in reverse
pack order matched the original direct catalog pins. Reopening the
physical 1M, 10M and 100M synthetic generations verified full coverage
without advancing a head. Timings belong to the commits in the records.

The [local repository generation candidate](REPOSITORY-GENERATIONS-CANDIDATE.md)
integrates A with a retained pack and manifest root under #11. Its 128-byte
named ref selects both the root and projection. The 72-byte standalone
index head has no repository authority. The HTTP client and fixtures live
only in the lab. Provider semantics, durable remote ref replacement, cold
devices, power loss and a public format commitment remain outside these results.
