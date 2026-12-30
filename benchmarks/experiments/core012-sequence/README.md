# CORE-VERIFY-004 · sequential content reads

Isolated #186 experiment on engineering commit
`63663bf8eaff4c1c159cba0de6a540c579d53ad8`. Start with a disposable copy
of the reduced pair **with integrity enabled**. Apply `sequence.patch`
to its source root and `tests.patch` to the corresponding staged test
tree. Use a fresh copy for each arm. Production files, the API baseline
and the existing worker tests stay intact in the engineering checkout.

The source patch removes the positional branch, worker count, channel
and linked cancellation source. Every stream uses the unchanged
sequential implementation. The only other source change describes
file reads in XML documentation. A one-worker positional build still
has a producer, a channel and a worker, so it remains a separate control.

## Exact inputs and outputs

Use LF bytes. Reject any difference in the before or after hash, including
an apparently successful fuzzy patch. Check each diff with
`git -c core.autocrlf=false -c core.eol=lf apply --check` before repeating
the same command without `--check` in the copy. The package harness does
this for both patches.

| File | SHA-256 before | SHA-256 after |
| --- | --- | --- |
| src/ChunkShift/Manifest/CsmIntegrityVerifier.cs | 56bdc639dd51bda9c9c9c432ab87677e15d974440e0bf2b11e52027873df883b | 466ee46dbd4eac4323d5e0400e4a1de541130f9cbd28b0cf1a37e7a988a7ec90 |
| src/ChunkShift/ChunkManifest.cs | c703dc17b1f219cf5acac4b703cba6b333c57c2ba1aec7b16464736e8a1db7a0 | 6c4cc5683231bbf668fe15a37b1c3bb9f306d06a18a0a49cc481881f8dcf2de2 |
| tests/ChunkShift.Tests/Manifest/VerifyIntegrityBufferTests.cs | 2a7bbd0cacdcbc73b54b6ff3dae37905406902abfa00e2fb067a4f0dee6d8784 | e8d7c82d6450b483518b9b53ec4ff4b7796769cacdd298ffa43c20bb8f2bc44e |
| tests/ChunkShift.Tests/Manifest/VerifyContentIntegrityTests.cs | 409cfb63060c605478b7ddb2c43083b3c6942cc283c2e974229df13181debec7 | ecb282fff5cbe737e8cf5163a7fe881ecb9a60e0f323ff88a3de17a0fc0c3827 |

## Checks and boundaries

Run the staged Manifest tests on both target frameworks. Keep the
parallel control's original tests. The sequence variant has no CPU-based
skips. Its two threshold theories use a read-only FileStream with a
nonzero prefix at 4, 8, 12 and 16 MiB and one byte on either side.
The pool counts actual array lengths, including 17 extra bytes per loan
in the success cases. A separate one-byte EOF probe overlaps the active
content loan. Growth, incremental hashing beyond 4 MiB, fallback,
non-seekable streams and the D1 distinction remain covered. A 5 MiB
single record also checks strict rejection on a real file.

New or renamed cases for TRX selection follow. Expect 44 buffer cases
including the retained sequential and writable/derived stream tests.

```text
ChunkShift.Tests.Manifest.VerifyIntegrityBufferTests.ReadOnlyFile_OneContentLeaseOverlapsOnlyTheEofProbe
ChunkShift.Tests.Manifest.VerifyIntegrityBufferTests.ReadOnlyFile_CancellationBeforeFirstReadCannotValidateModifiedContent
ChunkShift.Tests.Manifest.VerifyIntegrityBufferTests.ReadOnlyFile_PreCancelledCallKeepsBothStreamsOpen
ChunkShift.Tests.Manifest.VerifyIntegrityBufferTests.ReadOnlyFile_RentCancellationWithoutCallerCancellationIsNotSuccess
ChunkShift.Tests.Manifest.VerifyIntegrityBufferTests.ReadOnlyFile_FirstRentFailurePropagatesWithManyRanges
ChunkShift.Tests.Manifest.VerifyIntegrityBufferTests.ReadOnlyFile_CancelPendingManifestReadReturnsTheContentLease
ChunkShift.Tests.Manifest.VerifyIntegrityBufferTests.ReadOnlyFile_ReadFaultReturnsTheActiveLease
ChunkShift.Tests.Manifest.VerifyIntegrityBufferTests.ReadOnlyFile_MalformedTrailerReturnsTheActiveLease
ChunkShift.Tests.Manifest.VerifyIntegrityBufferTests.ReadOnlyFile_FirstObservedFaultWins
ChunkShift.Tests.Manifest.VerifyIntegrityBufferTests.ReadOnlyFile_ThrowingCallbackCannotReplaceInvalidManifestError
ChunkShift.Tests.Manifest.VerifyIntegrityBufferTests.ReadOnlyFile_ThrowingCallbackCannotReplaceContentReadError
ChunkShift.Tests.Manifest.VerifyContentIntegrityTests.ValidAndMutatedLargeFile_VerifiesOnlyTheRequestedSuffix
```

The timing and order of reads, errors and token callbacks can change.
A first observed failure ends sequential work. There is no worker error
to arbitrate against a malformed trailer. The tests inject a closed file
before a read and cancellation while the manifest awaits EOF. They do
not establish interruption of in-flight OS reads. Check late cancellation
at manifest EOF separately, particularly after an earlier content
mismatch. Neither a source diff nor these checks qualify a release.
