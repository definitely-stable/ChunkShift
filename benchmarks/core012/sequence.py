"""Rehearse the sequential-only integrity API in a disposable package tree."""
from collections import Counter

from pack import REPO, apply_reviewed

SCOPE = "sequential-integrity"
BLOCKS = 30
EXPERIMENT = REPO / "benchmarks/experiments/core012-sequence"
PRODUCT = {
    "src/ChunkShift/Manifest/CsmIntegrityVerifier.cs": [
        "56bdc639dd51bda9c9c9c432ab87677e15d974440e0bf2b11e52027873df883b",
        "466ee46dbd4eac4323d5e0400e4a1de541130f9cbd28b0cf1a37e7a988a7ec90"],
    "src/ChunkShift/ChunkManifest.cs": [
        "c703dc17b1f219cf5acac4b703cba6b333c57c2ba1aec7b16464736e8a1db7a0",
        "6c4cc5683231bbf668fe15a37b1c3bb9f306d06a18a0a49cc481881f8dcf2de2"],
}
TESTS = {
    "tests/ChunkShift.Tests/Manifest/VerifyIntegrityBufferTests.cs": [
        "2a7bbd0cacdcbc73b54b6ff3dae37905406902abfa00e2fb067a4f0dee6d8784",
        "e8d7c82d6450b483518b9b53ec4ff4b7796769cacdd298ffa43c20bb8f2bc44e"],
    "tests/ChunkShift.Tests/Manifest/VerifyContentIntegrityTests.cs": [
        "409cfb63060c605478b7ddb2c43083b3c6942cc283c2e974229df13181debec7",
        "ecb282fff5cbe737e8cf5163a7fe881ecb9a60e0f323ff88a3de17a0fc0c3827"],
}


def product(root):
    return apply_reviewed(root, EXPERIMENT / "sequence.patch",
                          "c8dce87a41c8e5e9fb72c66e42de35a9dafb71dab4a448c68f3c13fcefdd8394", PRODUCT)


def tests(root):
    return apply_reviewed(root, EXPERIMENT / "tests.patch",
                          "48bc88956f42bae178436cb12619e0fdd9eb6c6b5f9470cccedfe6cdb09e03fc", TESTS)


def file_cases():
    """Names reported by xUnit. Check individual thresholds, including both sides."""
    for method in ("OneContentLeaseOverlapsOnlyTheEofProbe",
                   "CancellationBeforeFirstReadCannotValidateModifiedContent"):
        for mib in (4, 8, 12, 16):
            for delta in (-1, 0, 1):
                yield f"{method}(length: {(mib << 20) + delta})"
    for full in ("False", "True"):
        yield f"FirstObservedFaultWins(fullBatch: {full})"
    yield from ("PreCancelledCallKeepsBothStreamsOpen", "RentCancellationWithoutCallerCancellationIsNotSuccess",
                "FirstRentFailurePropagatesWithManyRanges", "CancelPendingManifestReadReturnsTheContentLease",
                "ReadFaultReturnsTheActiveLease", "MalformedTrailerReturnsTheActiveLease",
                "ThrowingCallbackCannotReplaceInvalidManifestError", "ThrowingCallbackCannotReplaceContentReadError")


def check_coverage(names):
    prefix = "ChunkShift.Tests.Manifest.VerifyIntegrityBufferTests."
    series = prefix + "ReadOnlyFile_"
    observed = Counter(n[len(series):] for n in names if n.startswith(series))
    if observed != Counter(file_cases()) or any(n.startswith(prefix + "Parallel_") for n in names):
        raise ValueError(f"wrong sequential file coverage: {observed}")
    large = "ChunkShift.Tests.Manifest.VerifyContentIntegrityTests.ValidAndMutatedLargeFile_VerifiesOnlyTheRequestedSuffix("
    if len({n for n in names if n.startswith(large)}) != 3:
        raise ValueError("incomplete large file tests")
