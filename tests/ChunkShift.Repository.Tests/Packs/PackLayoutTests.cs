using System.Numerics;
using ChunkShift.Primitives;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.Tests.Packs;

public sealed class PackLayoutTests
{
    private static HashSuiteId Sha => HashSuiteIds.Sha256V1;
    private static HashSuiteId Blake => HashSuiteIds.Blake3256V1;

    [Fact]
    public void WireAndImplementationHaveDifferentCeilings()
    {
        Assert.Equal(168, PackLayout.Measure(0, 0).PhysicalBytes);
        Assert.Equal(228, PackLayout.Measure(0, 1).PhysicalBytes);
        Assert.Equal(new PackLayoutSize(67, 91, 127, 231), PackLayout.Measure(3, 1));
        Assert.Throws<ArgumentOutOfRangeException>(() => PackLayout.Measure(-1, 0));
        Assert.Throws<ArgumentOutOfRangeException>(() => PackLayout.Measure(0, -1));
        Assert.Throws<ArgumentOutOfRangeException>(() => PackLayout.Measure(1, 0));
        Assert.True(PackLayout.FitsWire(uint.MaxValue, 1));
        Assert.False(PackLayout.FitsWire(1UL << 32, 1));
        Assert.False(PackLayout.FitsWire(ulong.MaxValue, uint.MaxValue));
        const ulong largest = ulong.MaxValue - 168 - 60UL * uint.MaxValue;
        Assert.True(PackLayout.FitsWire(largest, uint.MaxValue));
        Assert.False(PackLayout.FitsWire(largest + 1, uint.MaxValue));
        const long payload = long.MaxValue - 168 - 60L * int.MaxValue;
        Assert.Equal(long.MaxValue, PackLayout.Measure(payload, int.MaxValue).PhysicalBytes);
        Assert.Throws<NotSupportedException>(() => PackLayout.Measure(payload + 1, int.MaxValue));
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public void LengthsAreCheckedBeforeConversion(bool raw)
    {
        var limits = new PackLimits();
        bool Accept(long value) => limits.CanAppend(256, Sha, 0, 0, 0, Sha,
            raw ? value : 0, raw ? 0 : value);
        Assert.Throws<ArgumentOutOfRangeException>(() => Accept(-1));
        foreach (long value in new long[] { 0, 1, 256 << 10, 16 << 20 })
        {
            Assert.True(Accept(value));
        }
        Assert.Throws<PackLimitException>(() => Accept((16 << 20) + 1));
        Assert.Throws<NotSupportedException>(() => Accept(int.MaxValue));
        Assert.Throws<NotSupportedException>(() => Accept(1L << 31));
        Assert.Throws<NotSupportedException>(() => Accept(uint.MaxValue));
        Assert.Throws<ArgumentOutOfRangeException>(() => Accept(1L << 32));
    }

    [Fact]
    public void IndependentHardLimitsTargetAndSuite()
    {
        var limits = new PackLimits { MaxPhysicalBytes = 500 };
        Assert.True(limits.CanAppend(300, Sha, 0, 0, 0, Sha, 272, 272));
        Assert.False(limits.CanAppend(300, Sha, 1, 301, 73, Sha, 0, 0));
        Assert.Throws<PackLimitException>(() => limits.CanAppend(300, Sha, 1, 228, 0, Blake, 273, 273));
        Assert.False(limits.CanAppend(500, Sha, 1, 228, 0, Blake, 1, 1));
        Assert.True(limits.CanAppend(300, Sha, 1, 230, 2, Sha, 4000, 10));
        Assert.False(limits.CanAppend(299, Sha, 1, 230, 2, Sha, 4000, 10));
        Assert.False(limits.CanAppend(500, Sha, 1, 440, 2, Sha, 1, 1));
        var exact = new PackLimits { MaxIndexBytes = 60 * 65_536 };
        Assert.True(exact.CanAppend(1 << 24, Sha, 65_535, 168 + 60 * 65_535, 0, Sha, 0, 0));
        Assert.False(exact.CanAppend(1 << 24, Sha, 65_536, 168 + 60 * 65_536, 0, Sha, 0, 0));
        Assert.False((exact with { MaxIndexBytes = exact.MaxIndexBytes - 1 })
            .CanAppend(1 << 24, Sha, 65_535, 168 + 60 * 65_535, 0, Sha, 0, 0));
        Assert.False((exact with { MaxIndexBytes = exact.MaxIndexBytes + 60 })
            .CanAppend(1 << 24, Sha, 65_536, 168 + 60 * 65_536, 0, Sha, 0, 0));
    }

    [Fact]
    public void AdmissionMatchesWideIntegerOracle()
    {
        var random = new Random(144);
        for (int step = 0; step < 10_000; ++step)
        {
            uint n = (uint)random.NextInt64(0, 1L << 32);
            ulong d = (ulong)random.NextInt64() * 2;
            BigInteger total = 168 + (BigInteger)n * 60 + d;
            Assert.Equal(total <= ulong.MaxValue && d <= (BigInteger)n * uint.MaxValue, PackLayout.FitsWire(d, n));

            int count = random.Next(0, 50);
            int raw = random.Next(0, 512), stored = random.Next(0, 512);
            int payload = count * random.Next(0, 512);
            long physical = 168 + 60 * count + payload;
            int target = random.Next(228, 8192);
            var limits = new PackLimits
            {
                MaxFrames = count + random.Next(0, 2) + (count == 0 ? 1 : 0),
                MaxIndexBytes = Math.Max(60, 60 * count + random.Next(0, 120)),
                MaxDecodedBytes = payload + random.Next(512, 1024)
            };
            var incoming = count == 0 || random.Next(4) != 0 ? Sha : Blake;
            BigInteger next = 168 + 60 * ((BigInteger)count + 1) + payload + stored;
            bool expected = count == 0 || (incoming == Sha && next <= target &&
                count + 1 <= limits.MaxFrames && 60 * (count + 1) <= limits.MaxIndexBytes &&
                payload + raw <= limits.MaxDecodedBytes);
            Assert.True(expected == limits.CanAppend(target, Sha, count, physical, payload, incoming, raw, stored),
                $"seed=144 step={step} n={count} payload={payload} raw={raw} stored={stored} target={target}");
        }
    }
}
