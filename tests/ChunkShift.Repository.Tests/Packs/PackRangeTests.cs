using ChunkShift.Repository.Packs;
using static System.Buffers.Binary.BinaryPrimitives;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Packs;

public sealed class PackRangeTests
{
    [Fact]
    public async Task DiscoveryIndexAndSingleFrameAreSeparateRanges()
    {
        var (bytes, descriptor) = await BuildAsync(Sha, [0], "abc"u8.ToArray(), [42, 43]);
        using var source = new Instrumented(bytes) { Position = 17 };
        var tail = await PackReader.DiscoverTailAsync(source, Limits);
        Assert.Equal((bytes.LongLength - 104, 104), Assert.Single(source.Reads));
        Assert.Equal(0, source.TerminalChanges);
        source.Reads.Clear();
        var index = await PackReader.OpenIndexAsync(source, Limits);
        Assert.Equal(70, tail.DirectoryOffset);
        Assert.Equal(168 + 64 * 3, index.MetadataBytes);
        Assert.Equal([(bytes.LongLength - 104, 104), (0L, 64), (70L, 180)], source.Reads);
        source.Reads.Clear();
        Assert.False(index.TryLocate(Key("abc"u8, Blake), out _));
        Assert.False(index.TryLocate(Key("absent"u8), out _));
        Assert.True(index.TryLocate(Key("abc"u8), out var frame));
        Assert.Equal(1, frame.Ordinal);
        Assert.Throws<ArgumentOutOfRangeException>(() => index.At(-1));
        Assert.Throws<ArgumentOutOfRangeException>(() => index.At(3));
        await Assert.ThrowsAsync<KeyNotFoundException>(async () => await index.ReadVerifiedFrameAsync(Key("abc"u8, Blake)));
        await Assert.ThrowsAsync<InvalidDataException>(async () => await index.ReadVerifiedFrameAsync(Key("abc"u8), 4));
        Assert.Empty(source.Reads);
        Assert.Equal("abc"u8.ToArray(), await index.ReadVerifiedFrameAsync(Key("abc"u8), 3));
        Assert.Equal((65L, 3), Assert.Single(source.Reads));
        source.Reads.Clear();
        await PackReader.VerifyAsync(source, Limits, descriptor);
        Assert.Equal([(bytes.LongLength - 104, 104), (0L, 64), (70L, 180), (64L, 1), (65L, 3), (68L, 2)], source.Reads);
    }

    [Fact]
    public async Task RebuildCombinesWholeFramesAndReadsOversizedFramesAlone()
    {
        const int batch = 64 * 1024;
        var (bytes, descriptor) = await BuildAsync(Sha, [1], [], new byte[batch - 1],
            [3, 4], new byte[batch + 1], [5], [6]);
        using var source = new Instrumented(bytes);
        var verified = await PackVerification.VerifyForRebuildAsync(source, Limits, default);
        Assert.Equal(descriptor, verified.Descriptor);
        Assert.False(verified.MatchedExpected);
        Assert.Equal([(64L, batch), (64L + batch, 2), (66L + batch, batch + 1),
            (67L + 2 * batch, 2)], source.Reads.Skip(3));
    }

    [Fact]
    public async Task RebuildRespectsSmallAndZeroStoredLimitsAndShortReads()
    {
        var (bytes, descriptor) = await BuildAsync(Blake, [1], [2, 3], [4], [5, 6, 7]);
        var limited = Limits with { MaxStoredBytes = 3 };
        using var source = new Instrumented(bytes);
        Assert.Equal(descriptor, (await PackVerification.VerifyForRebuildAsync(source, limited, default)).Descriptor);
        Assert.Equal([(64L, 3), (67L, 1), (68L, 3)], source.Reads.Skip(3));
        using var fragmented = new Instrumented(bytes) { Fragment = 2 };
        Assert.Equal(descriptor, (await PackVerification.VerifyForRebuildAsync(fragmented, limited, default)).Descriptor);

        var (empty, expected) = await BuildAsync(Sha, Array.Empty<byte>());
        using var zero = new Instrumented(empty);
        var result = await PackVerification.VerifyForRebuildAsync(zero, Limits with { MaxStoredBytes = 0 }, default);
        Assert.Equal(expected, result.Descriptor);
        Assert.Equal(3, zero.Reads.Count);
    }

    [Fact]
    public async Task RebuildValidatesEveryFrameInsideABatchAndRejectsLengthChanges()
    {
        var (image, _) = await BuildAsync(Sha, [1], [2], [3]);
        using var changing = new Instrumented(image) { ChangeOn = 4, Change = -1 };
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            PackVerification.VerifyForRebuildAsync(changing, Limits, default));
        Assert.Equal((64L, 3), changing.Reads[^1]);

        // Change just the middle CRC, retaining correct payload and logical keys.
        // Then change just the payload with a matching CRC but the old key.
        WriteUInt32LittleEndian(image.AsSpan(67 + 24 + 16), ~Crc(uint.MaxValue, [4]));
        var tail = image.AsSpan(^104);
        WriteUInt32LittleEndian(tail[12..], ~Crc(Crc(uint.MaxValue, image.AsSpan(0, 64)), image.AsSpan(67, 180)));
        WriteUInt32LittleEndian(tail[96..], ~Crc(uint.MaxValue, tail[..96]));
        await RejectMiddleFrameAsync();
        image[65] = 4;
        await RejectMiddleFrameAsync();

        async Task RejectMiddleFrameAsync()
        {
            using var invalid = new Instrumented(image);
            await Assert.ThrowsAsync<InvalidDataException>(() =>
                PackVerification.VerifyForRebuildAsync(invalid, Limits, default));
            Assert.Equal((64L, 3), invalid.Reads[^1]);
        }
    }

    [Fact]
    public async Task HardLimitsAreCheckedBeforePayloadOrIndexAllocation()
    {
        var (bytes, descriptor) = await BuildAsync(Sha, "abc"u8.ToArray());
        var exact = Limits with
        {
            MaxPhysicalBytes = 231, MaxFrames = 1, MaxIndexBytes = 60, MaxMetadataBytes = 232,
            MaxStoredBytes = 3, MaxRawBytes = 3, MaxDecodedBytes = 3, MaxMaterializedBytes = 2,
        };
        using var source = new Instrumented(bytes);
        var verified = await PackReader.VerifyAsync(source, exact, descriptor);
        source.Reads.Clear();
        await Assert.ThrowsAsync<PackLimitException>(async () => await verified.Index.ReadVerifiedFrameAsync(Key("abc"u8)));
        await Assert.ThrowsAsync<PackLimitException>(() => PackReader.VerifyAsync(source, exact with { MaxPhysicalBytes = 230 }));
        Assert.Empty(source.Reads);
        foreach (var limits in new[]
        {
            exact with { MaxFrames = 0 }, exact with { MaxMetadataBytes = 231 },
            exact with { MaxIndexBytes = 59 }, exact with { MaxStoredBytes = 2 }
        })
        {
            source.Reads.Clear();
            await Assert.ThrowsAsync<PackLimitException>(() => PackReader.VerifyAsync(source, limits));
            Assert.Equal((127L, 104), Assert.Single(source.Reads));
        }
        foreach (var limits in new[] { exact with { MaxRawBytes = 2 }, exact with { MaxDecodedBytes = 2 } })
        {
            source.Reads.Clear();
            await Assert.ThrowsAsync<PackLimitException>(() => PackReader.VerifyAsync(source, limits));
            Assert.Equal([(127L, 104), (0L, 64), (67L, 60)], source.Reads);
        }
        source.Reads.Clear();
        await Assert.ThrowsAsync<PackLimitException>(() =>
            PackReader.VerifyAsync(source, exact with { MaxMetadataBytes = 263 }, descriptor, true));
        Assert.Equal((127L, 104), Assert.Single(source.Reads));
        await PackReader.VerifyAsync(source, exact with { MaxMetadataBytes = 264 }, descriptor, true);
    }

    [Fact]
    public async Task SelectedRawFrameAboveFourGiBUsesFullWidthOffsets()
    {
        // Only the header, selected bytes and metadata exist. Touching an
        // earlier frame fails the test. This is a structural open, not full verification.
        const long hole = 1L << 32;
        const int n = 257;
        var (one, _) = await BuildAsync(Sha, "abc"u8.ToArray());
        byte[] image = new byte[168 + n * 60 + 3];
        one.AsSpan(0, 67).CopyTo(image);
        int hashes = 67 + n * 24;
        for (int i = 0; i < n - 1; ++i)
        {
            var entry = image.AsSpan(67 + 24 * i, 24);
            WriteUInt64LittleEndian(entry, 64UL + ((ulong)i << 24));
            WriteUInt32LittleEndian(entry[8..], 1 << 24);
            WriteUInt32LittleEndian(entry[12..], 1 << 24);
            var hash = image.AsSpan(hashes + 36 * i, 36);
            hash[31] = (byte)i;
            WriteUInt32LittleEndian(hash[32..], (uint)i);
        }
        one.AsSpan(67, 24).CopyTo(image.AsSpan(hashes - 24));
        WriteUInt64LittleEndian(image.AsSpan(hashes - 24), 64 + hole);
        one.AsSpan(91).CopyTo(image.AsSpan(hashes + 36 * (n - 1)));
        WriteUInt32LittleEndian(image.AsSpan(^108), n - 1);
        var tail = image.AsSpan(^104);
        WriteUInt32LittleEndian(tail[8..], n);
        WriteUInt64LittleEndian(tail[16..], hole + 3);
        WriteUInt64LittleEndian(tail[24..], hole + 67);
        WriteUInt64LittleEndian(tail[32..], 24 * n);
        WriteUInt64LittleEndian(tail[40..], (ulong)(hole + hashes));
        WriteUInt64LittleEndian(tail[48..], n * 36);
        WriteUInt64LittleEndian(tail[72..], (ulong)(image.LongLength + hole - 104));
        WriteUInt64LittleEndian(tail[88..], (ulong)(image.LongLength + hole));
        WriteUInt32LittleEndian(tail[12..], ~Crc(Crc(uint.MaxValue, image.AsSpan(0, 64)), image.AsSpan(67, 60 * n)));
        WriteUInt32LittleEndian(tail[96..], ~Crc(uint.MaxValue, tail[..96]));
        using var source = new Instrumented(image, hole);
        var limits = Limits with { MaxPhysicalBytes = source.Length, MaxDecodedBytes = hole + 3 };
        var index = await PackReader.OpenIndexAsync(source, limits);
        Assert.Equal(hole + 3, index.DecodedBytes);
        Assert.Equal(hole + 64, index.At(n - 1).Offset);
        Assert.Equal("abc"u8.ToArray(), await index.ReadVerifiedFrameAsync(Key("abc"u8), 3));
        Assert.Equal([(source.Length - 104, 104), (0L, 64), (hole + 67, 60 * n), (hole + 64, 3)], source.Reads);
    }

    [Fact]
    public async Task ExtremeFrameCountCannotNarrowOrTriggerAnIndexRead()
    {
        var (image, _) = await BuildAsync(Sha, "abc"u8.ToArray());
        long hole = 60L * (uint.MaxValue - 1);
        using var source = new Instrumented(image, hole);
        var tail = image.AsSpan(^104);
        WriteUInt32LittleEndian(tail[8..], uint.MaxValue);
        WriteUInt64LittleEndian(tail[72..], (ulong)source.Length - 104);
        WriteUInt64LittleEndian(tail[88..], (ulong)source.Length);
        WriteUInt32LittleEndian(tail[96..], ~Crc(uint.MaxValue, tail[..96]));
        await Assert.ThrowsAsync<NotSupportedException>(() =>
            PackReader.OpenIndexAsync(source, Limits with { MaxPhysicalBytes = source.Length }));
        Assert.Equal((source.Length - 104, 104), Assert.Single(source.Reads));
    }

    private static uint Crc(uint value, ReadOnlySpan<byte> bytes)
    {
        foreach (byte b in bytes)
        {
            value ^= b;
            for (int bit = 0; bit < 8; ++bit)
            {
                value = (value >> 1) ^ ((value & 1) == 1 ? 0x82f63b78u : 0u);
            }
        }
        return value;
    }

    [Fact]
    public async Task ShortReadsSharePositionAcrossConcurrentOpensAndLookups()
    {
        byte[][] data = [[1], [1, 2, 3], [4, 5]];
        var (bytes, _) = await BuildAsync(Blake, data);
        using var stream = new Instrumented(bytes) { Fragment = 1 };
        await PackReader.DiscoverTailAsync(stream, Limits);
        Assert.Equal(104, stream.Reads.Count);
        Assert.Equal([(bytes.LongLength - 104, 104), (bytes.LongLength - 103, 103)], stream.Reads.Take(2));
        var indexes = await Task.WhenAll(Enumerable.Range(0, 3).Select(_ => PackReader.OpenIndexAsync(stream, Limits)));
        var reads = await Task.WhenAll(Enumerable.Range(0, 64).Select(i =>
            indexes[i % 3].ReadVerifiedFrameAsync(Key(data[i % 3], Blake)).AsTask()));
        for (int i = 0; i < reads.Length; i++) Assert.Equal(data[i % 3], reads[i]);
    }

    [Fact]
    public async Task InvalidCountsExtentChangesCancellationAndIoFailuresAreNeverAccepted()
    {
        var (bytes, _) = await BuildAsync(Sha, "abc"u8.ToArray());
        foreach (int count in new[] { -1, 0, 105 })
        {
            using var broken = new Instrumented(bytes) { ForcedRead = count };
            await Assert.ThrowsAsync<InvalidDataException>(() => PackReader.DiscoverTailAsync(broken, Limits));
        }
        foreach (int change in new[] { -1, 1 })
        {
            for (int step = 1; step <= 4; ++step)
            {
                using var changing = new Instrumented(bytes) { ChangeOn = step, Change = change };
                await Assert.ThrowsAsync<InvalidDataException>(() => PackReader.VerifyAsync(changing, Limits));
            }
        }
        using var io = new Instrumented(bytes) { Throw = true };
        await Assert.ThrowsAsync<IOException>(() => PackReader.VerifyAsync(io, Limits));
        using var cannotSeek = new Instrumented(bytes) { Seekable = false };
        await Assert.ThrowsAsync<ArgumentException>(() => PackReader.OpenIndexAsync(cannotSeek, Limits));
        using var invalidSeek = new Instrumented(bytes) { Drift = 1 };
        await Assert.ThrowsAsync<InvalidDataException>(() => PackReader.OpenIndexAsync(invalidSeek, Limits));
        using var cancel = new CancellationTokenSource();
        using var interrupted = new Instrumented(bytes) { Cancel = cancel };
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() =>
            PackReader.VerifyAsync(interrupted, Limits, ct: cancel.Token));
        Assert.Single(interrupted.Reads);
        using var output = new MemoryStream { Position = 1 };
        Assert.Throws<ArgumentException>(() => new PackWriter(output, Sha, Limits, 4096));
    }

    private sealed class Instrumented(byte[] image, long gap = 0) : Stream
    {
        internal List<(long Offset, int Length)> Reads { get; } = [];
        internal int? ForcedRead { get; init; }
        internal int Fragment { get; init; } = int.MaxValue;
        internal bool Throw { get; init; }
        internal bool Seekable { get; init; } = true;
        internal int ChangeOn { get; init; }
        internal int Change { get; init; }
        internal int TerminalChanges { get; private set; }
        internal int Drift { get; init; }
        internal CancellationTokenSource? Cancel { get; init; }
        public override long Length => image.Length + gap + TerminalChanges;
        public override long Position { get; set => field = value + Drift; }
        public override bool CanSeek => Seekable;
        public override bool CanRead => true;
        public override bool CanWrite => false;

        public override async ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default)
        {
            Reads.Add((Position, buffer.Length));
            if (Throw) throw new IOException("injected");
            if (ForcedRead.HasValue) return ForcedRead.Value;
            if (Fragment != int.MaxValue) await Task.Yield();
            int requested = Math.Min(buffer.Length, Fragment);
            int start = checked((int)(Position >= 64 ? Position - gap : Position));
            image.AsMemory(start, requested).CopyTo(buffer);
            Position += requested;
            if (Reads.Count == ChangeOn) TerminalChanges = Change;
            Cancel?.Cancel();
            return requested;
        }

        public override int Read(byte[] buffer, int offset, int count) => throw new NotSupportedException();
        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();
        public override void Flush() => throw new NotSupportedException();
        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();
        public override void SetLength(long value) => throw new NotSupportedException();
    }
}
