using ChunkShift.Hashing;
using ChunkShift.Manifest;
using ChunkShift.Primitives;

namespace ChunkShift.Tests.Manifest;

public sealed class CsmRangesTests
{
    [Theory]
    [InlineData(false, false)]
    [InlineData(false, true)]
    [InlineData(true, false)]
    [InlineData(true, true)]
    public async Task EveryBoundaryAndRandomRangeReconstructsTheExactBytes(
        bool sha256, bool indexed)
    {
        HashSuiteId suite = sha256 ? HashSuiteIds.Sha256V1 : HashSuiteIds.Blake3256V1;
        byte[][] chunks = ["hello"u8.ToArray(), [42], "hello"u8.ToArray(),
            CsmBytes.CreateXorShiftBytes(831, 83), [0, 0], [42]];
        byte[] source = chunks.SelectMany(data => data).ToArray();
        byte[] bytes = await EncodeAsync(suite, indexed, chunks);
        var random = new Random(134);
        var ranges = new List<(int Start, int Length)>();
        int position = 0;
        foreach (byte[] chunk in chunks)
        {
            ranges.Add((position, chunk.Length));
            foreach (int d in new[] { -1, 0, 1 })
            {
                int boundary = Math.Max(0, position + d);
                ranges.Add((boundary, source.Length - boundary));
                ranges.Add((0, boundary));
            }
            position += chunk.Length;
        }

        ranges.Add((source.Length - 1, 1));
        ranges.Add((source.Length, 0));
        for (int i = 0; i < 50; i++)
        {
            int start = random.Next(source.Length + 1);
            ranges.Add((start, random.Next(source.Length - start + 1)));
        }

        foreach (var (start, length) in ranges)
        {
            using var input = new ShortReads(bytes, seekable: false);
            var (info, slices) = await ReadAsync(input, start, length);
            Assert.Equal(suite, info.HashSuite);
            Assert.Equal(indexed, info.HasBlockIndex);
            Assert.Equal(bytes.Length, input.BytesRead);
            Assert.True(input.CanRead);
            using var output = new MemoryStream();
            long previous = -1;
            foreach (var slice in slices)
            {
                ChunkInfo chunk = slice.Chunk;
                Assert.Equal(suite, slice.HashSuite);
                Assert.True(chunk.Index > previous);
                previous = chunk.Index;
                Assert.Equal(start + output.Length, chunk.Offset + slice.Offset);
                Assert.InRange(slice.Length, 1, chunk.Length - slice.Offset);
                byte[] data = chunks[chunk.Index];
                Assert.Equal(data.Length, chunk.Length);
                Assert.Equal(HashSuiteHasher.Hash(suite, data), chunk.Id.Value);
                output.Write(data, slice.Offset, slice.Length);
            }

            Assert.Equal(source.AsSpan(start, length).ToArray(), output.ToArray());
        }
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task EmptyOneChunkAndEof(bool indexed)
    {
        byte[] empty = await EncodeAsync(HashSuiteIds.Default, indexed);
        using var zero = new MemoryStream(empty);
        Assert.Empty((await ReadAsync(zero, 0, 0)).Slices);
        byte[] one = await EncodeAsync(HashSuiteIds.Default, indexed, [10, 20, 30]);
        using var input = new MemoryStream(one);
        CsmSlice slice = Assert.Single((await ReadAsync(input, 1, 1)).Slices);
        Assert.Equal((0L, 0L, 3, 1, 1), (slice.Chunk.Index, slice.Chunk.Offset,
            slice.Chunk.Length, slice.Offset, slice.Length));
        input.Position = 0;
        Assert.Empty((await ReadAsync(input, 3, 0)).Slices);
    }

    [Theory]
    [InlineData(-1, 0)]
    [InlineData(0, -1)]
    [InlineData(0, 4)]
    [InlineData(3, 1)]
    [InlineData(4, 0)]
    [InlineData(long.MaxValue, 0)]
    public async Task InvalidRangesCannotProduceASuccessfulPlan(long start, long length)
    {
        byte[] bytes = await EncodeAsync(HashSuiteIds.Default, true, [1, 2, 3]);
        using var input = new ShortReads(bytes, seekable: false);
        await Assert.ThrowsAsync<ArgumentOutOfRangeException>(() => ReadAsync(input, start, length));
        if (start < 0 || length < 0)
            Assert.Equal(0, input.BytesRead);
        else
            Assert.Equal(bytes.Length, input.BytesRead);
    }

    [Fact]
    public async Task EndOverflowFailsBeforeReadingButAnExactInt64EndWorks()
    {
        using var source = new MemoryStream();
        await Assert.ThrowsAsync<OverflowException>(() => ReadAsync(source, long.MaxValue - 1, 2));
        var range = new CsmRanges.Window(long.MaxValue - 1, 1);
        range.CheckBounds(long.MaxValue);
        Assert.True(range.TryTake(HashSuiteIds.Default,
            new ChunkInfo(12, long.MaxValue - 8, 8, default), out var slice));
        Assert.Equal((7, 1), (slice.Offset, slice.Length));
        range.CheckCoverage();
    }

    [Fact]
    public async Task OrdinalsAndOffsetsRemainDistinctBeyondInt32()
    {
        using var input = new MemoryStream();
        using var encoder = await CsmEncoderSession.CreateAsync(input, HashSuiteIds.Default,
            new ChunkingProfileId("test.large.v1"), default, true, default);
        for (int i = 0; i < 3; i++)
            await encoder.AppendAsync(default, int.MaxValue, default);
        await encoder.CompleteAsync(default);
        input.Position = 0;
        var (_, slices) = await ReadAsync(input, 2L * int.MaxValue - 5, 6);
        Assert.Equal(2, slices.Count);
        Assert.Equal(1, slices[0].Chunk.Index);
        Assert.Equal(2, slices[1].Chunk.Index);
        Assert.Equal(2L * int.MaxValue, slices[1].Chunk.Offset);
        Assert.Equal(slices[0].Chunk.Id, slices[1].Chunk.Id);
        Assert.Equal((int.MaxValue - 5, 5), (slices[0].Offset, slices[0].Length));
        Assert.Equal((0, 1), (slices[1].Offset, slices[1].Length));
    }

    [Fact]
    public async Task AShortPrefixStillRequiresAValidTailAndAllFollowingBlocks()
    {
        byte[] bytes = await CsmBytes.CreateSyntheticAsync(4097, true);
        int second = CsmBytes.FindSection(bytes, CsmFormat.ChunkBlock, occurrence: 1);
        bytes[second + 40] ^= 1;
        int calls = 0;
        using var corrupt = new MemoryStream(bytes);
        var result = await CsmRanges.ReadForwardAsync(corrupt, 0, 1, (_, _) =>
        {
            calls++;
            return ValueTask.CompletedTask;
        });
        Assert.Equal(1, calls);
        Assert.False(result.IsValid);
        Assert.True(result.Failures.HasFlag(ManifestVerificationFailure.BlockCrc));
        bytes[second + 40] ^= 1;
        bytes[^40] ^= 1;
        using var badDigest = new MemoryStream(bytes);
        result = await CsmRanges.ReadForwardAsync(badDigest, 0, 0, static (_, _) =>
            throw new InvalidOperationException());
        Assert.Equal(ManifestVerificationFailure.FileDigest, result.Failures);
        using var truncated = new MemoryStream(bytes[..^1]);
        await Assert.ThrowsAsync<InvalidDataException>(() => ReadAsync(truncated, 0, 1));
    }

    [Fact]
    public async Task AsynchronousCallbackBackpressureAndCancellationAreObserved()
    {
        byte[] bytes = await EncodeAsync(HashSuiteIds.Default, true, [0], [1]);
        using var input = new MemoryStream(bytes);
        using var cancellation = new CancellationTokenSource();
        int calls = 0;
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() =>
            CsmRanges.ReadForwardAsync(input, 0, 2, async (_, ct) =>
            {
                calls++;
                await Task.Yield();
                Assert.Equal(cancellation.Token, ct);
                cancellation.Cancel();
            }, cancellation.Token));
        Assert.Equal(1, calls);
        Assert.True(input.CanRead);
    }

    internal static async Task<(ManifestInfo Info, List<CsmSlice> Slices)> ReadAsync(
        Stream source, long start, long length)
    {
        var slices = new List<CsmSlice>();
        var verification = await CsmRanges.ReadForwardAsync(source, start, length, (slice, _) =>
        {
            slices.Add(slice);
            return ValueTask.CompletedTask;
        });
        Assert.True(verification.IsValid);
        return (verification.Manifest, slices);
    }

    internal static async Task<byte[]> EncodeAsync(HashSuiteId suite, bool indexed, params byte[][] chunks)
    {
        using var encoded = new MemoryStream();
        using var encoder = await CsmEncoderSession.CreateAsync(encoded, suite,
            new ChunkingProfileId("test.ranges.v1"), default, indexed, default);
        foreach (byte[] data in chunks)
            await encoder.AppendAsync(new ChunkId(HashSuiteHasher.Hash(suite, data)), (uint)data.Length, default);
        await encoder.CompleteAsync(default);
        return encoded.ToArray();
    }

    internal sealed class ShortReads(byte[] data, bool seekable) : MemoryStream(data)
    {
        internal long BytesRead { get; private set; }
        public override bool CanSeek => seekable;
        public override long Position
        {
            get => seekable ? base.Position : throw new NotSupportedException();
            set
            {
                if (!seekable) throw new NotSupportedException();
                base.Position = value;
            }
        }

        public override long Length => seekable ? base.Length : throw new NotSupportedException();

        public override async ValueTask<int> ReadAsync(Memory<byte> buffer,
            CancellationToken cancellationToken = default)
        {
            int count = await base.ReadAsync(buffer[..Math.Min(buffer.Length, 7)], cancellationToken);
            BytesRead += count;
            return count;
        }
    }
}
