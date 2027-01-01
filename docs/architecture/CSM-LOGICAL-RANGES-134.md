# Internal CSM logical ranges

[Issue #134](https://github.com/definitely-stable/ChunkShift/issues/134) ·
[RFC-0001 §8](RFC-0001-target-architecture-2026.md) ·
[CSM v1](CSM-V1-CANDIDATE.md)

A range describes bytes of **reconstructed content**. CSM section offsets,
physical chunk placement, codecs, request grouping and transport do not
enter the result. This is an internal composition point. It changes no
published surface, identifiers, profiles or wire bytes.

## Interval and result

- `[start, start + length)` uses checked signed 64-bit arithmetic. Negative
  values and either endpoint beyond EOF throw `ArgumentOutOfRangeException`.
  A nonrepresentable sum throws `OverflowException` before reading the input.
- Every start through EOF accepts length zero and emits nothing. Ending
  exactly at a chunk boundary excludes the following chunk.
- A `CsmSlice` carries the manifest hash suite, the original `ChunkInfo`
  (occurrence index, absolute logical chunk offset, full length, exact ID),
  and a positive length at a chunk-relative offset. Full middle chunks have
  offset zero. Repeated IDs retain all occurrences in order. Adjacent slices
  cover the interval without gaps or overlaps. A successful plan covers
  exactly `length` bytes.

## One-shot streaming

`CsmRanges.ReadForwardAsync` starts at the caller's current stream position.
It requires only forward reads and works with or without BIDX. Ownership
remains with the caller. The callback is awaited before advancing. The
caller must not use the same stream concurrently.

Like `ManifestReader`, the planner delivers **provisional** occurrences after
the enclosing CBLK passes CRC. It validates the complete representation,
including any unused suffix, optional index and EOF. Success requires normal
return **and** `IsValid`. A caller must discard staged output on any failure,
including late integrity verdicts, a short requested range, callback failure
or cancellation. Externally supplied identity expectations must also match
before committing output. Manifest verification alone proves neither
authenticity nor the bytes of a physical chunk.

The existing reader determines structural, unsupported-feature, integrity and
profile verdicts. For valid inputs the final totals check establishes the EOF
bound even when the stream exposes no length. Validation errors precede the
EOF range check. The time to the first slice grows with the preceding CBLKs,
plus bounded read-ahead and batching. Successful completion is linear in
the entire representation, including for a zero-length interval. The
planner retains one 256-entry batch and a cursor in addition to the reader's
existing bounded block, buffers and optional BIDX validation state. There
is no accumulated output list or index of chunk IDs.

## Preparing a seekable CSM for repeated requests

`CsmRangeIndex.PrepareAsync` admits a caller-owned seekable stream at its
current position. It verifies the whole CSM once, returning exactly the
manifest-only verdict and an index only on success with a BIDX. A malformed
BIDX fails admission. A valid representation without BIDX is rewound to
its original position for forward use. One-shot or nonseekable callers
can use the streaming path directly.

The regular reader already checks the BIDX header, entry count and **every**
entry against the observed CBLK sequence. The session keeps that verified
offset table in memory. An opt-in path also records a 256-bit hash of each
complete CBLK with the manifest-selected suite, over the same bytes used
for verification, including its section header and checksum. These are
private, transient integrity checks. No change to a CSM v1 record, identity
or persisted index is involved.

A request binary-searches the greatest first content offset no later than
the requested start. Each needed CBLK extends to the next verified CBLK or
CEND offset. Offsets are relative to the original CSM start, including when
embedded after a stream prefix. The reader seeks directly to each selected
record, copies bounded reads to a private buffer and checks the full hash
**before** trusting its contents. It uses the authenticated first chunk
index and lengths, supporting irregular block grouping. It stops upon exact
coverage. Empty intervals require no CBLK. Each session accepts one active
consumer. The caller owns the source and must not concurrently manipulate it.

A successful lookup attests only to slices of the admitted representation.
No entry is accepted by CRC alone or by the presence of a valid-looking
trailer. A later modification of a selected block, including one with a
fresh CRC, fails closed. Untouched bytes (including an unused on-disk BIDX)
are not read again and receive no fresh whole-file verdict. The session
belongs to that source and physical representation, never to a bare logical
ID shared across encodings. The consumer must pin expected identity and
generation separately. No proof can be exported to open another session.

### Bounds

- Admission is linear. Validated BIDX entries and block hashes use two
  bounded arrays of 16 and 32 bytes per slot. With the existing 262,144-entry
  operational cap, their combined maximum backing capacity is 12 MiB before
  array headers. Transient allocations during geometric growth, the reader
  and runtime overhead are separate. A non-indexed stream exceeding the cap
  retains its existing forward semantics.
- Queries take logarithmic index search and one decode per intersecting
  block, each containing at most 4,096 entries. Reads use a reusable
  scratch buffer and a private record buffer. Each holds either 4,096 or
  147,500 bytes and grows at most once. A source may deliver a full record
  in one read. Neither array is sized from an unverified length. The ordinary
  forward reader does not collect block hashes.
- Callers stage output until successful completion. A failed operation
  may have delivered earlier, independently verified blocks. Cancellation
  and callback exceptions release the single-reader guard.

## Local repository consumer

`ManifestWindows.OpenAsync` opens a manifest by ordinal in a pinned read
view. Admission pays both the repository's existing pass over the physical
file (descriptor size and SHA-256) and the CSM verification pass. It checks
the manifest identity, hash suite and size against the pinned descriptor.
The caller retains the view until the session closes. Indexed queries
reuse that admitted representation. Each query without a BIDX rewinds,
streams and checks the resulting identity, file digest and physical length.

`ReadAsync` delivers borrowed windows, valid only during the awaited callback.
Each carries the retained head, first chunk ordinal and output offset relative
to the requested interval. Within the window, targets start at zero and
advance in occurrence order. The existing verified reader accepts at most
256 slices, 8 MiB of output and 8 MiB of distinct raw frames per window.
Duplicate keys count once toward the raw budget and once per occurrence
toward output. A single frame exceeding the decode limit fails explicitly.

The consumer must resolve through the same retained head and stage bytes
until all windows succeed. The integration tests use direct BatchLocate
and a verified local range source while a newer generation exists. Core
keeps the planner internal and grants the repository assembly access.
There is no reverse project dependency. Physical coalescing and transport
remain separate work under [#13](https://github.com/definitely-stable/ChunkShift/issues/13)
and [#148](https://github.com/definitely-stable/ChunkShift/issues/148).
