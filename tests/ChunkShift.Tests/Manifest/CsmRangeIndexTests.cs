using System.Buffers.Binary;
using ChunkShift.Manifest;
using ChunkShift.Primitives;
using static ChunkShift.Tests.Manifest.CsmRangesTests;

namespace ChunkShift.Tests.Manifest;

public sealed class CsmRangeIndexTests
{
    [Theory]
    [MemberData(nameof(CsmIndependentVectorTests.VectorNames), MemberType = typeof(CsmIndependentVectorTests))]
    public async Task BothPlannersRespectExistingCsmVerdicts(string name)
    {
        byte[] bytes = File.ReadAllBytes(Path.Combine(AppContext.BaseDirectory, "Fixtures", "CsmV1", name));
        using var oracle = new MemoryStream(bytes);
        using var forward = new ShortReads(bytes, seekable: false);
        using var seekable = new MemoryStream(bytes);
        ManifestVerificationResult expected;
        try
        {
            expected = await ChunkManifest.VerifyManifestAsync(oracle);
        }
        catch (Exception ex) when (ex is InvalidDataException or NotSupportedException)
        {
            await Assert.ThrowsAsync(ex.GetType(), () => CsmRanges.ReadForwardAsync(forward, 0, 0, Unexpected));
            await Assert.ThrowsAsync(ex.GetType(), () => CsmRangeIndex.PrepareAsync(seekable));
            return;
        }

        var streamed = await CsmRanges.ReadForwardAsync(forward, 0, 0, Unexpected);
        var (prepared, index) = await CsmRangeIndex.PrepareAsync(seekable);
        Assert.Equal(expected.Failures, streamed.Failures);
        Assert.Equal(expected.Failures, prepared.Failures);
        Assert.Equal(expected.IsValid && expected.Manifest.HasBlockIndex, index != null);
        if (!expected.IsValid) return;
        long length = expected.Manifest.ContentLength;
        using var reference = new MemoryStream(bytes);
        var (_, slices) = await ReadAsync(reference, 0, length);
        if (index == null)
        {
            Assert.Equal(0, seekable.Position);
            Assert.Equal(slices, (await ReadAsync(seekable, 0, length)).Slices);
        }
        else
        {
            var (actual, blocks) = await IndexedAsync(index, 0, length);
            Assert.Equal(expected.Manifest.ChunkBlockCount, blocks);
            Assert.Equal(slices, actual);
        }
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task BinarySearchMatchesForwardWithAndWithoutBidx(bool sha256)
    {
        HashSuiteId suite = sha256 ? HashSuiteIds.Sha256V1 : HashSuiteIds.Blake3256V1;
        byte[][] chunks = Enumerable.Range(0, 8201)
            .Select(i => CsmBytes.CreateXorShiftBytes(1 + i % 7, (uint)(i % 7 + 1)))
            .ToArray();
        byte[] source = chunks.SelectMany(data => data).ToArray();
        byte[] indexed = await EncodeAsync(suite, true, chunks);
        byte[] plain = await EncodeAsync(suite, false, chunks);

        const int prefix = 29;
        using var input = new ShortReads([.. new byte[prefix], .. indexed], seekable: true)
            { Position = prefix };
        var (verification, index) = await CsmRangeIndex.PrepareAsync(input);
        Assert.True(verification.IsValid);
        Assert.NotNull(index);
        Assert.Equal(indexed.Length, input.BytesRead);
        var random = new Random(134);
        var ranges = new List<(int Start, int Length)>
        {
            (0, 0), (0, 1), (0, source.Length), (source.Length, 0), (source.Length - 1, 1),
        };
        int[] boundaries = [0, chunks.Take(4096).Sum(x => x.Length),
            chunks.Take(8192).Sum(x => x.Length), source.Length];
        foreach (int block in new[] { 1, 2 })
        {
            foreach (int delta in new[] { -1, 0, 1 })
            {
                ranges.Add((boundaries[block] + delta, 1));
                ranges.Add((boundaries[block] + delta, 8));
                ranges.Add((boundaries[block] - 6, 6 + delta));
            }
        }
        for (int i = 0; i < 10; i++)
        {
            int start = random.Next(source.Length);
            ranges.Add((start, random.Next(source.Length - start + 1)));
        }

        foreach (var (start, length) in ranges)
        {
            long before = input.BytesRead;
            var (actual, blocks) = await IndexedAsync(index, start, length);
            int expectedBlocks = 0, expectedReads = 0;
            for (int i = 0; i < 3; i++)
            {
                if (length == 0 || boundaries[i] >= start + length || boundaries[i + 1] <= start) continue;
                expectedBlocks++;
                int offset = CsmBytes.FindSection(indexed, CsmFormat.ChunkBlock, occurrence: i);
                expectedReads += CsmBytes.GetSectionRecordLength(indexed, offset);
            }
            Assert.Equal(expectedBlocks, blocks);
            Assert.Equal(expectedReads, input.BytesRead - before);
            using var stream = new MemoryStream(plain);
            var (info, expected) = await ReadAsync(stream, start, length);
            Assert.Equal(info.ManifestId, index.Manifest.ManifestId);
            Assert.Equal(expected, actual);
            Assert.Equal(source.AsSpan(start, length).ToArray(),
                actual.SelectMany(x => chunks[x.Chunk.Index].Skip(x.Offset).Take(x.Length)).ToArray());
        }
    }

    [Fact]
    public async Task IndexUsesVerifiedBlockBoundariesNotAnAssumedBlockCapacity()
    {
        byte[] original = await EncodeAsync(HashSuiteIds.Default, true, [1], [2]);
        byte[] regrouped = SplitTwoEntries(original);
        using var reference = new MemoryStream(original);
        using var input = new MemoryStream(regrouped);
        var (info, expected) = await ReadAsync(reference, 1, 1);
        var (verification, index) = await CsmRangeIndex.PrepareAsync(input);
        Assert.True(verification.IsValid);
        Assert.NotNull(index);
        Assert.Equal(info.ManifestId, index.Manifest.ManifestId);
        Assert.NotEqual(info.FileDigest, index.Manifest.FileDigest);
        Assert.Equal(2, index.Manifest.ChunkBlockCount);
        var (actual, blocks) = await IndexedAsync(index, 1, 1);
        Assert.Equal(1, blocks);
        Assert.Equal(expected, actual);
        Assert.Equal(2, (await IndexedAsync(index, 0, 2)).Blocks);
    }

    [Fact]
    public async Task ARepairedCrcCannotAuthorizeChangedChunkBytes()
    {
        byte[] bytes = await CsmBytes.CreateSyntheticAsync(4097, true);
        using var input = new MemoryStream(bytes);
        var (_, index) = await CsmRangeIndex.PrepareAsync(input);
        Assert.NotNull(index);
        int second = CsmBytes.FindSection(bytes, CsmFormat.ChunkBlock, occurrence: 1);
        bytes[second + 40] ^= 1;
        CsmBytes.RewriteBlockCrc(bytes, second);
        CsmBytes.RewritePhysicalDigest(bytes);
        // Earlier ranges remain anchored to the verified session without a
        // new verdict on any untouched, potentially changed section.
        Assert.Equal(1, (await IndexedAsync(index, 0, 1)).Blocks);
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            index.ReadAsync(index.Manifest.ContentLength - 1, 1, Unexpected));
    }

    [Fact]
    public async Task BadBidxDoesNotFallBackToAForwardSuccess()
    {
        byte[] bytes = await CsmBytes.CreateSyntheticAsync(5000, true);
        int bidx = CsmBytes.FindSection(bytes, CsmFormat.BlockIndex);
        bytes[bidx + 24 + 16] ^= 1;
        CsmBytes.RewritePhysicalDigest(bytes);
        using var input = new MemoryStream(bytes);
        await Assert.ThrowsAsync<InvalidDataException>(() => CsmRangeIndex.PrepareAsync(input));
        input.Position = 0;
        await Assert.ThrowsAsync<InvalidDataException>(() => ReadAsync(input, 0, 1));
    }

    [Fact]
    public async Task EmptyInvalidAndCancelledRequestsNeverTouchPayload()
    {
        using var input = new ShortReads(await EncodeAsync(HashSuiteIds.Default, true), seekable: true);
        var (_, index) = await CsmRangeIndex.PrepareAsync(input);
        Assert.NotNull(index);
        long before = input.BytesRead;
        Assert.Equal(0, await index.ReadAsync(0, 0, Unexpected));
        await Assert.ThrowsAsync<ArgumentOutOfRangeException>(() => index.ReadAsync(1, 0, Unexpected));
        await Assert.ThrowsAsync<ArgumentOutOfRangeException>(() => index.ReadAsync(0, 1, Unexpected));
        await Assert.ThrowsAsync<OverflowException>(() => index.ReadAsync(long.MaxValue, 1, Unexpected));
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() =>
            index.ReadAsync(0, 0, Unexpected, new CancellationToken(canceled: true)));
        Assert.Equal(before, input.BytesRead);
    }

    [Fact]
    public async Task ReentrantCallsAreRejectedAndCancelledCallbacksReleaseTheSession()
    {
        using var input = new MemoryStream(await EncodeAsync(HashSuiteIds.Default, true, [1], [2]));
        var (_, index) = await CsmRangeIndex.PrepareAsync(input);
        Assert.NotNull(index);
        using var cancellation = new CancellationTokenSource();
        int calls = 0;
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() =>
            index.ReadAsync(0, 2, async (_, _) =>
            {
                calls++;
                await Assert.ThrowsAsync<InvalidOperationException>(() => index.ReadAsync(0, 1, Unexpected));
                cancellation.Cancel();
            }, cancellation.Token));
        Assert.Equal(1, calls);
        Assert.Equal(2, (await IndexedAsync(index, 0, 2)).Slices.Count);
        input.SetLength(input.Length - 1);
        await Assert.ThrowsAsync<InvalidDataException>(() => index.ReadAsync(0, 1, Unexpected));
    }

    [Fact]
    public async Task IndexedPositionsCanExceedInt32()
    {
        using var input = new MemoryStream();
        using var encoder = await CsmEncoderSession.CreateAsync(input, HashSuiteIds.Default,
            new ChunkingProfileId("test.large.index.v1"), default, true, default);
        for (int i = 0; i < 4097; i++)
            await encoder.AppendAsync(default, int.MaxValue, default);
        await encoder.CompleteAsync(default);
        long boundary = 4096L * int.MaxValue;
        input.Position = 0;
        var (_, reference) = await ReadAsync(input, boundary - 1, 2);
        input.Position = 0;
        var (_, index) = await CsmRangeIndex.PrepareAsync(input);
        Assert.NotNull(index);
        var (actual, blocks) = await IndexedAsync(index, boundary - 1, 2);
        Assert.Equal(2, blocks);
        Assert.Equal(reference, actual);
        Assert.Equal(boundary, actual[1].Chunk.Offset);
    }

    [Fact]
    public async Task ReadingUsesPrivateBytesAndRejectsBrokenStreamCounts()
    {
        byte[] bytes = await EncodeAsync(HashSuiteIds.Default, true, [1], [2]);
        using var input = new RetainingStream(bytes);
        var (_, reference) = await ReadAsync(input, 0, 2);
        input.Position = 0;
        var (_, index) = await CsmRangeIndex.PrepareAsync(input);
        Assert.NotNull(index);
        int delivered = 0;
        await index.ReadAsync(0, 2, (slice, _) =>
        {
            input.LastDestination.Span.Clear();
            Assert.Equal(reference[delivered++], slice);
            return ValueTask.CompletedTask;
        });
        Assert.Equal(2, delivered);

        input.ReturnCount = -1;
        await Assert.ThrowsAsync<InvalidOperationException>(() => IndexedAsync(index, 0, 1));
        input.ReturnCount = int.MaxValue;
        await Assert.ThrowsAsync<InvalidOperationException>(() => IndexedAsync(index, 0, 1));
        input.ReturnCount = 0;
        await Assert.ThrowsAsync<InvalidDataException>(() => IndexedAsync(index, 0, 1));
    }

    [Fact]
    public async Task SeekableFullReadsUseOneRequestPerSelectedBlock()
    {
        byte[] bytes = await CsmBytes.CreateSyntheticAsync(4097, true);
        using var source = new RetainingStream(bytes);
        var (_, index) = await CsmRangeIndex.PrepareAsync(source);
        Assert.NotNull(index);
        int before = source.Calls;
        var (_, blocks) = await IndexedAsync(index, 0, index.Manifest.ContentLength);
        Assert.Equal(2, blocks);
        Assert.Equal(blocks, source.Calls - before);
    }

    private sealed class RetainingStream(byte[] data) : MemoryStream(data)
    {
        internal Memory<byte> LastDestination { get; private set; }
        internal int? ReturnCount { get; set; }
        internal int Calls { get; private set; }
        public override ValueTask<int> ReadAsync(Memory<byte> buffer,
            CancellationToken cancellationToken = default)
        {
            Calls++;
            LastDestination = buffer;
            return ReturnCount is int count ? ValueTask.FromResult(count)
                : base.ReadAsync(buffer, cancellationToken);
        }
    }

    private static ValueTask Unexpected(CsmSlice slice, CancellationToken token) =>
        throw new InvalidOperationException("No slices were expected.");

    private static async Task<(List<CsmSlice> Slices, int Blocks)> IndexedAsync(
        CsmRangeIndex index, long start, long length)
    {
        var slices = new List<CsmSlice>();
        int blocks = await index.ReadAsync(start, length, (slice, _) =>
        {
            slices.Add(slice);
            return ValueTask.CompletedTask;
        });
        return (slices, blocks);
    }

    // Independently regroup a two-entry, one-byte-per-entry CSM into two
    // short CBLKs, leaving CORE, CEND and the canonical ManifestId intact.
    private static byte[] SplitTwoEntries(byte[] original)
    {
        int first = CsmBytes.FindSection(original, CsmFormat.ChunkBlock);
        int cend = CsmBytes.FindSection(original, CsmFormat.ChunkEnd) + 44;
        int bidx = CsmBytes.FindSection(original, CsmFormat.BlockIndex) + 44;
        int foot = CsmBytes.FindSection(original, CsmFormat.Footer) + 60;
        byte[] result = new byte[original.Length + 60];
        original.AsSpan(0, first).CopyTo(result);
        for (int i = 0; i < 2; i++)
        {
            int offset = first + i * 80;
            original.AsSpan(first, 8).CopyTo(result.AsSpan(offset));
            BinaryPrimitives.WriteUInt64LittleEndian(result.AsSpan(offset + 8), 64);
            result[offset + 16] = 1;
            result[offset + 24] = result[offset + 32] = (byte)i;
            original.AsSpan(first + 40 + i * 32, 32).CopyTo(result.AsSpan(offset + 40));
            result[offset + 72] = 1;
            CsmBytes.RewriteBlockCrc(result, offset);
        }

        original.AsSpan(cend - 44, foot - 60 - (cend - 44)).CopyTo(result.AsSpan(cend));
        result[bidx + 8] = 40;
        result[bidx + 20] = 2;
        result[bidx + 40] = 1;
        BinaryPrimitives.WriteUInt64LittleEndian(result.AsSpan(bidx + 48), (ulong)(first + 80));
        original.AsSpan(foot - 60).CopyTo(result.AsSpan(foot));
        BinaryPrimitives.WriteUInt64LittleEndian(result.AsSpan(foot + 24), (ulong)cend);
        BinaryPrimitives.WriteUInt64LittleEndian(result.AsSpan(foot + 32), (ulong)bidx);
        result[foot + 48] = 2;
        BinaryPrimitives.WriteUInt64LittleEndian(result.AsSpan(foot + 72), (ulong)foot);
        BinaryPrimitives.WriteUInt64LittleEndian(result.AsSpan(foot + 80), (ulong)result.Length);
        CsmBytes.RewritePhysicalDigest(result);
        return result;
    }
}
