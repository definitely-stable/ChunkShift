using ChunkShift.Primitives;

namespace ChunkShift.Repository.Tests;

public sealed class ChunkDigestTests
{
    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public void ReusedStateStartsEachFrameWithAnEmptyDigest(bool blake)
    {
        HashSuiteId suite = blake ? HashSuiteIds.Blake3256V1 : HashSuiteIds.Sha256V1;
        using var digest = new ChunkDigest(suite);
        var input = new byte[2 * 65536 + 7];
        new Random(144).NextBytes(input);

        foreach (int length in new[] { input.Length, 0, 1, 63, 64, 65, 1023, 1024, 1025, 65536, 0, input.Length })
        {
            ReadOnlySpan<byte> bytes = input.AsSpan(0, length);
            int split = Math.Min(1023, length);
            digest.Append(bytes[..split]);
            digest.Append([]);
            digest.Append(bytes[split..]);
            Assert.Equal(ChunkDigest.Hash(suite, bytes), digest.FinishAndReset());
        }

        Assert.Equal(ChunkDigest.Hash(suite, []), digest.Finish());
        Assert.Throws<InvalidOperationException>(() => digest.Append([1]));
        Assert.Throws<InvalidOperationException>(() => digest.FinishAndReset());
    }

    [Fact]
    public void Blake3ReusesOneHasherAcrossFrames()
    {
        var suite = HashSuiteIds.Blake3256V1;
        var bytes = new byte[4097];
        new Random(127).NextBytes(bytes);
        ChunkId expected = ChunkDigest.Hash(suite, bytes);
        using var digest = new ChunkDigest(suite);

        _ = Measure();
        long allocated = Math.Min(Measure(), Measure());
        Assert.True(allocated <= 1024, $"Reusing a digest allocated {allocated} bytes over 512 frames.");

        long Measure()
        {
            bool valid = true;
            long before = GC.GetAllocatedBytesForCurrentThread();
            for (int i = 0; i < 512; i++)
            {
                digest.Append(bytes);
                valid &= digest.FinishAndReset() == expected;
            }

            long delta = GC.GetAllocatedBytesForCurrentThread() - before;
            Assert.True(valid);
            return delta;
        }
    }
}
