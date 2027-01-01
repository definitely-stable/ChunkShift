using ChunkShift.Repository.Packs;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Packs;

public sealed class PackSavingsBoundaryTests
{
    [Theory]
    [InlineData(1, false)]
    [InlineData(1, true)]
    [InlineData(3, false)]
    [InlineData(3, true)]
    public async Task ExactNetSavingsQualifyButOneMoreBasisPointForcesRaw(int level, bool blake)
    {
        // With the 24-byte directory and 36-byte hash entry, the Raw cost
        // is exactly 2000 bytes. Each saved byte is worth five basis points.
        // Measure the frame size for this codec build, without pinning its bytes.
        var raw = new byte[1940];
        var suite = blake ? Blake : Sha;
        var key = Key(raw, suite);
        using var baseline = new PackEncoder(Limits, level, minimumSavingsBps: 0);
        var candidate = baseline.Prepare(raw, key);
        Assert.Equal(PackEncoding.ZstdSingleChunk, candidate.Encoding);
        Assert.InRange(candidate.StoredLength, 1, raw.Length - 1);

        int threshold = 5 * (raw.Length - candidate.StoredLength);
        await CheckAsync(threshold, PackEncoding.ZstdSingleChunk, candidate.StoredLength);
        await CheckAsync(threshold + 1, PackEncoding.Raw, raw.Length);

        async Task CheckAsync(int minimum, PackEncoding expected, int storedLength)
        {
            using var encoder = new PackEncoder(Limits, level, minimum);
            using var output = new MemoryStream();
            using var writer = new PackWriter(output, suite, Limits, Limits.MaxPhysicalBytes);
            var frame = await writer.AppendAsync(encoder.Prepare(raw, key));
            Assert.Equal(1, encoder.Attempts);
            Assert.Equal(expected, frame.Encoding);
            Assert.Equal(storedLength, frame.StoredLength);
            var descriptor = await writer.CompleteAsync();
            Assert.Equal(168 + 60 + storedLength, descriptor.PhysicalBytes);
            var verified = await PackReader.VerifyAsync(output, Limits, descriptor);
            Assert.Equal(frame, verified.Index.At(0));
            Assert.Equal(raw, await verified.Index.ReadVerifiedFrameAsync(key, raw.Length));
        }
    }
}
