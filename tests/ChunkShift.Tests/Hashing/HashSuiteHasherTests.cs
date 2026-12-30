using System;
using ChunkShift.Hashing;
using ChunkShift.Primitives;

namespace ChunkShift.Tests.Hashing;

public class HashSuiteHasherTests
{
    [Theory]
    [MemberData(nameof(HashVectors.Blake3OfficialVectorsData), MemberType = typeof(HashVectors))]
    public void Blake3_OfficialVectors_Match(int length, string expected)
    {
        byte[] input = HashVectors.CreateInput(length);

        Hash256 digest = HashSuiteHasher.Hash(HashSuiteIds.Blake3256V1, input);

        Assert.Equal(expected, digest.ToHexLower());
    }

    [Theory]
    [MemberData(nameof(HashVectors.Blake3ChunkShiftScaleVectorsData), MemberType = typeof(HashVectors))]
    public void Blake3_ChunkShiftScaleVectors_Match(int length, string expected)
    {
        byte[] input = HashVectors.CreateInput(length);

        Hash256 digest = HashSuiteHasher.Hash(HashSuiteIds.Blake3256V1, input);

        Assert.Equal(expected, digest.ToHexLower());
    }

    [Fact]
    public void Blake3_OneShotStaysWithinAllocationBudgetFromTheFirstBatch()
    {
        const int iterations = 256;
#if NET8_0 && DEBUG
        // The unoptimized .NET 8 build disables the inlining hint. The
        // package itself then allocates 64 bytes per call until tier-up.
        const int backendBytesPerCall = 64;
#else
        const int backendBytesPerCall = 0;
#endif
        const long backendBudget = backendBytesPerCall * iterations;
        byte[] input = HashVectors.CreateInput(65537);
        Hash256 expected = HashSuiteHasher.Hash(HashSuiteIds.Blake3256V1, input);

        // Keep the first batch: warming up a loop would hide the .NET 8
        // regression. Under coverage CI observed 1,432 incidental bytes in
        // the second batch. Allow one such spike, retaining the 1 KiB check
        // on the other batch. Even one 24-byte object per call costs 6 KiB,
        // and the original 64-byte regression costs 16 KiB in the first batch.
        long first = Measure();
        long repeated = Measure();
        Assert.InRange(Math.Min(first, repeated), 0, backendBudget + 1024);
        Assert.InRange(Math.Max(first, repeated), 0, backendBudget + 4096);

        long Measure()
        {
            bool valid = true;
            long before = GC.GetAllocatedBytesForCurrentThread();
            for (int i = 0; i < iterations; i++)
            {
                valid &= HashSuiteHasher.Hash(HashSuiteIds.Blake3256V1, input) == expected;
            }

            long delta = GC.GetAllocatedBytesForCurrentThread() - before;
            Assert.True(valid);
            return delta;
        }
    }

    [Theory]
    [MemberData(nameof(HashVectors.Sha256VectorsData), MemberType = typeof(HashVectors))]
    public void Sha256_Vectors_Match(int length, string expected)
    {
        byte[] input = HashVectors.CreateInput(length);

        Hash256 digest = HashSuiteHasher.Hash(HashSuiteIds.Sha256V1, input);

        Assert.Equal(expected, digest.ToHexLower());
    }

    [Fact]
    public void Sha256_EmptyInput_MatchesStandardVector()
    {
        Hash256 digest = HashSuiteHasher.Hash(HashSuiteIds.Sha256V1, ReadOnlySpan<byte>.Empty);

        Assert.Equal(
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
            digest.ToHexLower());
    }

    [Fact]
    public void UnknownSuite_IsRejected()
    {
        var unknown = new HashSuiteId("chunkshift.unknown.v1");

        Assert.Throws<NotSupportedException>(() => HashSuiteHasher.Hash(unknown, ReadOnlySpan<byte>.Empty));
    }
}
