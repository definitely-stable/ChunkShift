# Repository Pack v1 · Fixed24

**CANDIDATE** · Refs #144, #10, #133. Internal to Repository. Requires project
review and cross-platform evidence before freeze.

This specifies the pack in [RFC-0001 §§12–13](RFC-0001-target-architecture-2026.md).
The [encoding decision](../research/results/REPO-COMP-138-DECISION-20261227-001.md)
and [placement decision](../research/results/REPO-LOC-001-EVIDENCE-20261227-001.md)
apply. MUST, MUST NOT and MAY specify interoperability. Limits called policy
below apply to an operation and have no effect on the encoded bytes.

## 1. Identities and scope

One immutable object carries one suite. The logical key is the pair
`(HashSuiteId, ChunkId)`. ChunkId is the full 32-byte suite digest of the
**exact uncompressed bytes**. Length is checked separately. No domain prefix,
profile, chunk boundary marker, compression parameter, index or pack name
enters that digest. There is no pack-wide chunking profile. CSM, CSP, CDC,
ManifestId and FileDigest retain their existing meanings.

PackId is an opaque 32-byte location identity chosen independently before
writing (cryptographically random, deterministic only for tests). All values
including all zeroes are legal. Never reuse an ID to rewrite a pack. PackDigest
is a separate, external SHA-256 of every byte in file order, including all
checksums and the complete trailer, for either suite. A descriptor binds
PackId, PackDigest, suite, exact physical length and frame count. Only comparison
with an independently trusted expectation establishes correspondence to that
expectation. Observing consistent internal hashes establishes no provenance,
freshness, catalog membership or rollback protection (RFC-0006, #139).

## 2. Canonical serialization

Unsigned little-endian integers. Byte intervals are half-open. Magic bytes
are exactly eight ASCII bytes without a terminator. Offsets in records are
absolute from byte zero. No alignment, padding, inline frame headers, gaps,
additional sections or trailing bytes. The fixed sections carry all PackMetadata.

For N unique frames and D the sum of stored lengths, in mathematical integers:

| Section | Absolute start | Exact bytes |
|---|---:|---:|
| Header | 0 | 64 |
| Payload, in physical order | 64 | D |
| FrameDirectory | 64 + D | 24 N |
| HashIndex | 64 + D + 24 N | 36 N |
| Footer | 64 + D + 60 N | 64 |
| Trailer | 128 + D + 60 N | 40 |
| EOF | 168 + D + 60 N | 0 |

N is in [1, 2^32 − 1]. Zero is only a planning state. An empty scanner
input emits no pack. A separate empty logical object is permitted and has
the suite's empty digest. Raw then has both lengths zero and CRC zero
(minimum physical size 228). Writers prefer Raw for that object. Zstd with
declared and decoded length zero and nonempty stored bytes is legal too.
This does not introduce zero-length CSM chunks.

### 2.1 Header

| Relative bytes | Field | Value |
|---|---|---|
| 0..8 | Magic | `CSHPACK1` |
| 8..10 | Version u16 | 1 |
| 10..12 | HeaderBytes u16 | 64 |
| 12..14 | HashSuiteCode u16 | 1 = `chunkshift.blake3-256.v1`, 2 = `chunkshift.sha256.v1` |
| 14..16 | Reserved | zero |
| 16..48 | PackId | opaque bytes in original order |
| 48..64 | Reserved | all zero |

### 2.2 FrameDirectory and HashIndex

One Fixed24 record per frame. Its zero-based position is FrameOrdinal.
A record occupies **24 bytes**. Every length fits u32, at most 4,294,967,295
bytes. A 4 GiB frame is unrepresentable. A pack can exceed 4 GiB.

| Relative bytes | Field | Value |
|---|---|---|
| 0..8 | PhysicalOffset u64 | next payload position |
| 8..12 | RawLength u32 | decoded bytes |
| 12..16 | StoredLength u32 | exact bytes of this frame in Payload |
| 16..20 | PhysicalCrc32C u32 | CRC32C over these stored bytes |
| 20..22 | Encoding u16 | 0 Raw, 1 ZstdSingleChunk |
| 22..24 | Flags u16 | zero |

Start the cursor at 64. Require offset equal to cursor, cursor at most
DirectoryOffset and StoredLength at most DirectoryOffset minus cursor.
Advance by StoredLength. Require final equality to DirectoryOffset. Adjacent
offsets can be equal only following zero stored bytes. Keep ingest/locality
order independently of the lookup ordering.

Each 36-byte HashIndex entry is ChunkId [0,32) and FrameOrdinal u32 [32,36).
Keys MUST increase strictly in unsigned lexicographic byte order. Ordinals
MUST be a permutation of [0,N). Check in linear time with a bounded bitmap
or inverse array. There is exactly one physical frame per key in a pack.
Across packs the same key MAY have different physical locations and encodings
with the same RawLength. Binary search by full key after suite check gives an
ordinal. The directory then has constant-time access.

### 2.3 Footer and Trailer

| Footer bytes | Field | Value |
|---|---|---|
| 0..8 | Magic | `CSHPKFT1` |
| 8..12 | FrameCount u32 | N |
| 12..16 | MetadataCrc32C u32 | see below |
| 16..24 | PayloadBytes u64 | D |
| 24..32 | DirectoryOffset u64 | 64 + D |
| 32..40 | DirectoryBytes u64 | 24 N |
| 40..48 | HashIndexOffset u64 | 64 + D + 24 N |
| 48..56 | HashIndexBytes u64 | 36 N |
| 56..60 | RequiredFeatureBits u32 | bit 0 iff any encoding 1 |
| 60..64 | OptionalFeatureBits u32 | writers emit zero |

| Trailer bytes | Field | Value |
|---|---|---|
| 0..8 | Magic | `CSHPKTR1` |
| 8..16 | FooterOffset u64 | physical length − 104 |
| 16..20 | FooterBytes u32 | 64 |
| 20..22 | Version u16 | 1 |
| 22..24 | Reserved | zero |
| 24..32 | PhysicalBytes u64 | exact file length |
| 32..36 | TailCrc32C u32 | see below |
| 36..40 | Reserved | zero, checked separately |

CRC32C is reflected Castagnoli (0x82f63b78), initial and final XOR all
ones, numeric check value 0xe3069283 for ASCII `123456789`. Initialize once
per domain and complement once at its end. MetadataCrc32C covers exact
Header || FrameDirectory || HashIndex in that order. This detects changes
to the ID, suite, locations or lookup keys without fetching payload.
TailCrc32C covers exact Footer || Trailer[0,32). This protects geometry
and feature discovery before fetching the index. CRC only detects accidental
corruption. Hardware acceleration must produce identical bytes and has a
portable fallback.

Reject unknown versions, suites, required bits, encodings, flags, any
nonzero reserved byte or incorrect magic/size. Ignore unknown optional bits
as hints **only**. They never alter layout, checks or semantics. Verify
required bit 0 in both directions. Any new decoding dependency requires a
mandatory feature or a new version. Footer features are emitted after
payload, with no backpatch.

## 3. Frame contract

* Raw contains exactly the logical bytes. Require StoredLength = RawLength.
* ZstdSingleChunk contains exactly one standard RFC 8878 frame, magic
  `28 b5 2f fd`. No skippable frames, concatenation, trailing bytes, external
  history or dictionaries. The Dictionary_ID field MUST be absent even for
  ID zero. Reject the reserved descriptor bit (3). Encoders clear unused bit
  4 and decoders ignore it. No ratio restriction on reads.
* Frame_Content_Size MUST be present and equal RawLength. For descriptor
  bits 7..6 equal to 0,1,2,3 its width is respectively 1 (single segment
  only), 2 (add 256), 4, 8 bytes. Single segment (bit 5) has window = FCS.
  Otherwise the window descriptor precedes FCS. With base =
  `1 << (10 + (descriptor >> 3))` in wide arithmetic, window =
  `base + (base >> 3) * (descriptor & 7)`. Absolute maximum **1,048,576**
  bytes, including dedicated packs. This matches the bounded standard
  workload and permits larger multi-segment content. Enforce any lower
  operational limit independently of output length.
* Parse three-byte block headers up to and including the last block (bit 0).
  Bits 2..1 select raw, RLE, compressed or invalid (3). Upper 21 bits are
  size. Enforce the RFC block bound min(window, 131072) on stored block
  size and decoded block output as applicable. RLE consumes one byte for
  the declared run. A frame ends immediately after the final block plus
  the four-byte content checksum if descriptor bit 2 is set. Verify that
  checksum when present. The codec must decode successfully with independent
  state, consume exactly the frame and produce exactly RawLength bytes.
  Neither an apparent end marker nor output size alone suffices.
* Writers can choose Raw or bounded zstd after verified dedup. Compare net
  savings including framing and index cost using wide arithmetic. A level,
  threshold, physical target and hardware backend are policy. No groups,
  delta, dictionaries or whole-pack compression.

## 4. Reader obligations and resource limits

1. **DiscoverTail** from actual length P. Enforce minimum and physical limit.
   Fetch exactly [P−104,P) in one logical range. Handle short reads, reject
   EOF/no progress and impossible counts. Check trailer, footer, tail CRC,
   required features and count. Before any count-derived allocation prove
   P ≥ 168 and 60 N ≤ P−168, enforce count, index and workspace caps, derive
   D = P−168−60 N, and compare every section coordinate against §2. Never
   add unchecked input coordinates. Reject unrepresentable products/sums.
2. **OpenIndex** adds Header and both tables with no payload I/O. Validate
   §2 and metadata CRC. Bound per-frame lengths, total decoded work and
   table storage including reverse lookup before use. This authenticates
   neither the pack nor a returned candidate location.
3. **ReadVerifiedFrame** binds the requested suite, key and any expected
   length before reading only its exact stored interval. First check
   physical CRC on the same private bytes the decoder consumes. Then check
   §3 and the suite digest of exactly the logical bytes. Expose bytes only
   after success. No partial output on error. Use independent limits on
   stored, decoded, materialized and codec working memory.
4. **VerifyPack** opens afresh on a single stable source, verifies every
   frame and hashes the same cached Header, actual payload bytes, parsed
   index and tail in file order. Compare all descriptor fields if supplied,
   distinguishing an observed digest from a matched expectation. A caller
   requiring physical trust must complete this comparison before release.
   Never reuse a verdict for another stream, path, generation or reread.
5. **Rebuild** accepts an explicit finite set of immutable candidates. Bound
   input count, physical and index bytes, decoded work and locations across
   packs. Verify each, reject repeated PackIds or contradictory lengths for
   one logical key, return all descriptors and the complete multiset of
   (suite, ChunkId, PackId, ordinal, offset, raw/stored lengths, encoding,
   CRC32C) independent of enumeration order, or fail the entire operation.
   An absent catalog authorizes no implicit adoption. Temporary files,
   unselected orphans and primary/alternate policy are outside this result.

Wire integers do not imply unlimited implementation support. The .NET path
uses nonnegative Int64 file positions and limits materialized lengths, table
sizes and counts to supported Int32 and Array.MaxLength ranges. Reject
unsupported sizes before narrowing. Bound resident metadata separately from
wire index bytes. Check aggregate credits by subtraction. Treat invalid
structure/integrity, unsupported features, resource refusal, descriptor
mismatch, I/O failure and cancellation distinctly. A caller must keep
sources stable, exclusive and independent through each operation. Offset
reads and length checks alone cannot prove immutability.

## 5. Writing and recovery

A private serial writer chooses a suite, streams payload, then emits directory,
sorted keys, footer and trailer. No destination seek or full payload buffering.
Admission includes all cold bytes, actual stored length and independent count,
index and physical ceilings. Reject an impossible single frame before rotation.
Rotate for suite, ceilings or policy target. Equality fits. A single legal frame
larger than the target gets a dedicated pack. Never split the logical object.
An error poisons the private build. No reader-visible partial success.

StrictDedupA keeps logical order and repeated occurrences. Verify duplicate
length, digest and actual byte equality against the owner-bound stored
representation before reuse. Repack may transfer independently verified
encoded frames unchanged after binding the exact copy bytes to that verification
and checking CRC again. Rebuild offsets, ordinals and cold sections, choose
a fresh ID and recompute the full digest. A CRC, path or timestamp is
insufficient for this binding.

For local visibility use an owned private temporary file, finish and flush,
close, verify against the descriptor and install without replacement on the
same filesystem. A failure after possible installation requires inspection.
Never delete a possibly installed pack or a competing object. This is object
visibility only. The [R1-C disposition](REPOSITORY-R1C-CLOSEOUT-SYNTHESIS-20261227.md)
remains Authority NONE / ACK UNKNOWN / Production DEFER. No catalog commit,
ref update, GC, power-loss or distributed durability claim.

## 6. Example and compatibility

For ID bytes 00 through 1f, suite 2, one Raw ASCII `abc`, the key is
`ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad`.
P = 231. Directory, hash index, footer and trailer start at 67, 91, 127,
191. Frame, metadata and tail CRC32C numeric values are 364b3fb7, 158c5a49,
559c051f. SHA-256 of the entire image is
`9096cf1f6c69181097e166de956cd54a70b92e9cdc6294a040b59d081e2c6506`.
The same logical content can use zstd `28b52ffd2003190000616263` (12
stored bytes, required bit 0 set). Offsets and physical checks then change.

[Experimental P0](REPOSITORY-R1B3C-RAW-PACK-WRITER-20261125.md) uses numeric
version 1 under CSRAWPK0 / CSRAWFT0 / CSRAWTR0. All three magics change.
The 32-byte directory loses four bytes per length, CRC moves from 24 to 16,
encoding from 28 to 20 and flags from 30 to 22. Index cost drops from 68 N
to 60 N. Minimum shrinks from 236 to 228. Footer offset 12 becomes metadata
CRC, 56 and 60 become feature masks. Trailer CRC expands its domain from the
32-byte prefix to include the preceding footer. Raw and zstd now coexist.
HashIndex, ID width, suite mapping and external digest scope stay the same.
Readers reject the other namespace. Do not infer the format by stride.
Historical P0 and CSCLAB03 remain separate experimental paths. To migrate,
fully verify old objects with the old reader, check new limits and write
fresh v1 packs, then verify and rebuild before any catalog transition.
