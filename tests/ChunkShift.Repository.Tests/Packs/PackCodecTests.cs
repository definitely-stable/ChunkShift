using ChunkShift.Repository.Packs;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Packs;

public sealed class PackCodecTests : IDisposable
{
    private readonly string _root = Directory.CreateTempSubdirectory("pack-codec-").FullName;

    [Theory]
    [InlineData(true, 1)]
    [InlineData(false, 3)]
    public async Task MixedRepresentationsAndVerifiedDedup(bool blake, int level)
    {
        var suite = blake ? Blake : Sha;
        var payload = new byte[256 * 1024];
        var noise = new byte[2000];
        new Random(138).NextBytes(noise);
        var options = new PackIngestOptions { CompressionLevel = level, TargetBytes = 2500 };
        using var session = new PackIngest(_root, options);
        var key = Key(payload, suite);
        await session.AppendAsync(payload, key);
        await session.AppendAsync(payload, key);
        await session.AppendAsync(noise, Key(noise, suite));
        Assert.True(session.ReservedBytes <= options.TargetBytes);
        await session.AppendAsync(new byte[500], Key(new byte[500], suite));
        await session.AppendAsync(new byte[777], Key(new byte[777], suite));
        await session.AppendAsync(new byte[555], Key(new byte[555], suite));
        await session.AppendAsync(payload, key);
        var result = await session.CompleteAsync();
        Assert.Equal(5, session.CompressionAttempts);
        Assert.Equal(5, result.Sequence.UniqueChunks);
        Assert.Equal(7, result.Sequence.Count);
        Assert.Equal(2, result.Packs.Count);
        Assert.Equal(2L * payload.Length, result.Sequence.LogicalBytes - result.UniqueRawBytes);
        Assert.True(result.StoredBytes < result.UniqueRawBytes);
        Assert.Equal(result.StoredBytes + 60 * 5 + 2 * 168, result.PhysicalBytes);
        Assert.Equal(PackEncoding.ZstdSingleChunk, result.Locations[0].Frame.Encoding);
        Assert.Equal(PackEncoding.Raw, result.Locations[1].Frame.Encoding);
        var rebuilt = await PackRebuilder.RebuildAsync(result.Paths, Limits, new());
        Assert.Equal(result.UniqueRawBytes, rebuilt.DecodedBytes);
        using var stream = File.OpenRead(result.Paths[0]);
        var index = await PackReader.OpenIndexAsync(stream, Limits);
        Assert.Equal(payload, await index.ReadVerifiedFrameAsync(key));
        Assert.Equal(noise, await index.ReadVerifiedFrameAsync(Key(noise, suite)));
    }

    [Fact]
    public async Task MaxRawLengthCanFitPhysicallyOnlyAfterCompression()
    {
        var payload = new byte[16 << 20];
        var limits = Limits with { MaxStoredBytes = 1024, MaxPhysicalBytes = 1024 };
        using var encoder = new PackEncoder(limits, 3);
        using var output = new MemoryStream();
        using var writer = new PackWriter(output, Sha, limits, 228);
        var key = Key(payload);
        var input = encoder.Prepare(payload, key);
        Assert.Equal(PackEncoding.ZstdSingleChunk, input.Encoding);
        Assert.Equal(0x50, input.Stored.Span[5]); // multi-segment, 1 MiB window
        Assert.True(writer.CanAppend(input));
        await writer.AppendAsync(input);
        Assert.False(writer.CanAppend(PackInput.Raw(ReadOnlyMemory<byte>.Empty, Key([]), limits)));
        var descriptor = await writer.CompleteAsync();
        Assert.InRange(descriptor.PhysicalBytes, 229, 1024);
        var verified = await PackReader.VerifyAsync(output, limits, descriptor);
        var restored = await verified.Index.ReadVerifiedFrameAsync(key);
        Assert.True(payload.AsSpan().SequenceEqual(restored));
        await Assert.ThrowsAsync<PackLimitException>(() =>
            PackReader.VerifyAsync(output, limits with { MaxWindowBytes = (1 << 20) - 1 }));
        await Assert.ThrowsAsync<PackLimitException>(() =>
            PackReader.OpenIndexAsync(output, limits with { MaxDecodedBytes = payload.Length - 1 }));
    }

    [Theory]
    [InlineData("28b52ffd2003190000616263", "abc")]
    [InlineData("28b52ffd200a53000061", "aaaaaaaaaa")]
    [InlineData("28b52ffd2000010000", "")]
    [InlineData("28b52ffd2003180000616263010000", "abc")]
    public async Task LargerEqualAndEmptyCompressedFramesAreReadable(string hex, string text)
    {
        var stored = Convert.FromHexString(hex);
        var raw = System.Text.Encoding.ASCII.GetBytes(text);
        var key = Key(raw);
        uint crc = ~RawPackCrc32C.Append(uint.MaxValue, stored);
        using var stream = new MemoryStream();
        using var writer = new PackWriter(stream, Sha, Limits, 4096);
        await writer.AppendAsync(PackInput.ImportZstd(key, raw.Length, stored, crc, Limits));
        var verified = await PackReader.VerifyAsync(stream, Limits, await writer.CompleteAsync());
        Assert.Equal(raw, await verified.Index.ReadVerifiedFrameAsync(key));
    }

    [Fact]
    public async Task OptionalCompressionFallbackAndStaleScratch()
    {
        var data = new byte[4096];
        var key = Key(data);
        using var fallback = new PackEncoder(Limits, 1, 10_000);
        Assert.Equal(PackEncoding.Raw, fallback.Prepare(data, key).Encoding);
        using var encoder = new PackEncoder(Limits, 3);
        Assert.Equal(PackEncoding.Raw, encoder.Prepare(ReadOnlyMemory<byte>.Empty, Key([])).Encoding);
        var prior = encoder.Prepare(data, key);
        Assert.Equal(PackEncoding.ZstdSingleChunk, prior.Encoding);
        var next = encoder.Prepare(data, key);
        Assert.InRange(encoder.ScratchBytes, data.Length, Limits.MaxCandidateBytes);
        Assert.Equal(prior.StoredLength, next.StoredLength);
        using var output = new MemoryStream();
        using var writer = new PackWriter(output, Sha, Limits, 4096);
        await Assert.ThrowsAsync<InvalidOperationException>(async () => await writer.AppendAsync(prior));
        await Assert.ThrowsAsync<InvalidOperationException>(() => writer.CompleteAsync());
    }

    [Fact]
    public async Task FailedDuplicateCheckAfterCompressionNeverPublishes()
    {
        var data = new byte[4096];
        using var session = new PackIngest(_root, new() { CompressionLevel = 3 });
        await session.AppendAsync(data, Key(data));
        await Assert.ThrowsAsync<InvalidDataException>(async () =>
            await session.AppendAsync(Enumerable.Repeat((byte)42, 4096).ToArray(), Key(data)));
        Assert.Empty(Directory.GetFiles(_root));
        Assert.Equal(0, session.ReservedBytes);
    }

    [Fact]
    public void ExactCompressedFitChargesStoredLengthAndNotCompressorWorkspace()
    {
        byte[] raw = new byte[4096];
        var key = Key(raw);
        using var baseline = new PackEncoder(Limits, 3);
        int size = baseline.Prepare(raw, key).StoredLength;
        Assert.InRange(size, 1, raw.Length - 1);
        var exact = Limits with { MaxStoredBytes = size, MaxPhysicalBytes = 228 + size };
        using var constrained = new PackEncoder(exact, 3);
        var input = constrained.Prepare(raw, key);
        Assert.Equal(PackEncoding.ZstdSingleChunk, input.Encoding);
        Assert.Equal(size, input.StoredLength);
        using var tooSmall = new PackEncoder(exact with { MaxStoredBytes = size - 1 }, 3);
        Assert.Throws<PackLimitException>(() => tooSmall.Prepare(raw, key));
    }

    public void Dispose() => Directory.Delete(_root, recursive: true);
}
