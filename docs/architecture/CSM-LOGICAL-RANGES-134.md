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
