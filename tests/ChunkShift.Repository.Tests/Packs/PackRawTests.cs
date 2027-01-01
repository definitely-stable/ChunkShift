using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.Tests.Packs;

internal static class PackFixtures
{
    internal static readonly PackLimits Limits = new();
    internal static readonly HashSuiteId Sha = HashSuiteIds.Sha256V1;
    internal static readonly HashSuiteId Blake = HashSuiteIds.Blake3256V1;
    internal static readonly PackId Id = new(Hash256.FromBytes(Enumerable.Range(0, 32).Select(x => (byte)x).ToArray()));

    internal static ChunkObjectKey Key(ReadOnlySpan<byte> raw, HashSuiteId? suite = null)
    {
        using var digest = new ChunkDigest(suite ?? Sha);
        digest.Append(raw);
        return new ChunkObjectKey(suite ?? Sha, digest.Finish());
    }

    internal static async Task<(byte[] Bytes, PackDescriptor Descriptor)> BuildAsync(HashSuiteId suite, params byte[][] raw)
    {
        using var output = new MemoryStream();
        using var writer = PackWriter.ForFixture(output, suite, Limits, Limits.MaxPhysicalBytes, Id);
        foreach (var bytes in raw)
        {
            await writer.AppendAsync(PackInput.Raw(bytes, Key(bytes, suite), Limits));
        }
        var descriptor = await writer.CompleteAsync();
        return (output.ToArray(), descriptor);
    }
}

public sealed class PackRawTests
{
    private static readonly byte[] Abc = "abc"u8.ToArray();
    private static readonly PackLimits Limits = PackFixtures.Limits;

    [Fact]
    public async Task RawAbcMatchesIndependentVector()
    {
        var (bytes, descriptor) = await PackFixtures.BuildAsync(PackFixtures.Sha, Abc);
        Assert.Equal(231, bytes.Length);
        Assert.Equal("9096cf1f6c69181097e166de956cd54a70b92e9cdc6294a040b59d081e2c6506",
            Convert.ToHexStringLower(SHA256.HashData(bytes)));
        Assert.Equal(Hash256.FromBytes(SHA256.HashData(bytes)), descriptor.PackDigest.Value);
        using var stream = new MemoryStream(bytes);
        var tail = await PackReader.DiscoverTailAsync(stream, Limits);
        Assert.Equal(67, tail.DirectoryOffset);
        Assert.Equal(0x158c5a49u, tail.MetadataCrc);
        var verified = await PackReader.VerifyAsync(stream, Limits, descriptor);
        Assert.True(verified.MatchedExpected);
        Assert.Equal(0x364b3fb7u, verified.Index.At(0).Crc32C);
        Assert.Equal(Abc, await verified.Index.ReadVerifiedFrameAsync(PackFixtures.Key(Abc), 3));
        Assert.False((await PackReader.VerifyAsync(stream, Limits)).MatchedExpected);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task PhysicalOrderAndExactStreamingInput(bool blake)
    {
        var suite = blake ? PackFixtures.Blake : PackFixtures.Sha;
        var data = new byte[256 * 1024];
        new Random(144).NextBytes(data);
        byte[][] payload = [data, [], Abc, [255], [42]];
        using var output = new MemoryStream();
        using var sink = new ForwardOnly(output);
        using var writer = PackWriter.ForFixture(sink, suite, Limits, Limits.MaxPhysicalBytes, default);
        foreach (var bytes in payload)
        {
            using var input = new MemoryStream(bytes);
            await writer.AppendRawAsync(input, PackFixtures.Key(bytes, suite), bytes.Length);
        }
        var expected = await writer.CompleteAsync();
        Assert.Equal(default, expected.PackId);
        Assert.Equal(168 + payload.Sum(b => b.Length) + 60 * payload.Length, output.Length);
        var pack = await PackReader.VerifyAsync(output, Limits, expected);
        long cursor = 64;
        for (int i = 0; i < payload.Length; ++i)
        {
            var key = PackFixtures.Key(payload[i], suite);
            Assert.True(pack.Index.TryLocate(key, out var location));
            Assert.Equal(pack.Index.At(i), location);
            Assert.Equal(cursor, location.Offset);
            Assert.Equal(payload[i], await pack.Index.ReadVerifiedFrameAsync(key));
            cursor += payload[i].Length;
        }
        Assert.False(pack.Index.TryLocate(new ChunkObjectKey(blake ? PackFixtures.Sha : PackFixtures.Blake,
            PackFixtures.Key(data, suite).ChunkId), out _));
    }

    [Fact]
    public async Task RejectsBeforeReadAndFaultedWriterNeverResumes()
    {
        using var output = new MemoryStream();
        using var writer = new PackWriter(output, PackFixtures.Sha, Limits, 228);
        using var input = new MemoryStream(Abc);
        await Assert.ThrowsAsync<ArgumentOutOfRangeException>(async () =>
            await writer.AppendRawAsync(input, PackFixtures.Key(Abc), 1L << 32));
        Assert.Equal(0, input.Position);
        Assert.Equal(0, output.Length);
        await Assert.ThrowsAsync<InvalidOperationException>(() => writer.CompleteAsync());
    }

    [Theory]
    [InlineData(2)]
    [InlineData(3)]
    [InlineData(4)]
    public async Task RefusesWrongLengthOrKey(int declared)
    {
        using var output = new MemoryStream();
        using var writer = new PackWriter(output, PackFixtures.Sha, Limits, 228);
        using var source = new MemoryStream(Abc);
        await Assert.ThrowsAsync<InvalidDataException>(async () =>
            await writer.AppendRawAsync(source, PackFixtures.Key("def"u8), declared));
        await Assert.ThrowsAsync<InvalidOperationException>(() => writer.CompleteAsync());
    }

    [Fact]
    public async Task DuplicateAndEmptyPackCannotSeal()
    {
        await Assert.ThrowsAsync<InvalidOperationException>(() => PackFixtures.BuildAsync(PackFixtures.Sha));
        await Assert.ThrowsAsync<InvalidDataException>(() => PackFixtures.BuildAsync(PackFixtures.Sha, Abc, Abc));
        var empty = await PackFixtures.BuildAsync(PackFixtures.Sha, Array.Empty<byte>());
        Assert.Equal(228, empty.Bytes.Length);
        using var file = new MemoryStream(empty.Bytes);
        var v = await PackReader.VerifyAsync(file, Limits, empty.Descriptor);
        Assert.Empty(await v.Index.ReadVerifiedFrameAsync(PackFixtures.Key([])));
    }

    private sealed class ForwardOnly(Stream inner) : Stream
    {
        public override bool CanSeek => false;
        public override bool CanRead => false;
        public override bool CanWrite => true;
        public override long Length => throw new NotSupportedException();
        public override long Position { get => throw new NotSupportedException(); set => throw new NotSupportedException(); }
        public override void Flush() => inner.Flush();
        public override int Read(byte[] buffer, int offset, int count) => throw new NotSupportedException();
        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();
        public override void SetLength(long value) => throw new NotSupportedException();
        public override void Write(byte[] buffer, int offset, int count) => inner.Write(buffer, offset, count);
    }
}
