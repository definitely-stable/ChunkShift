using ChunkShift.Repository.Packs;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Packs;

public sealed class PackBudgetTests : IDisposable
{
    private readonly string _root = Directory.CreateTempSubdirectory("pack-budget-").FullName;

    [Fact]
    public async Task MaximumDensityHasBoundedMetadataAndExactIndexAt65536()
    {
        const int count = 65_536;
        const int physical = 168 + (60 + 3) * count;
        var limits = Limits with
        {
            MaxFrames = count, MaxIndexBytes = count * 60, MaxPhysicalBytes = physical,
            MaxMetadataBytes = 168 + (64 << 10) + 128L * count, MaxRawBytes = 3, MaxStoredBytes = 3
        };
        using var output = new MemoryStream(physical);
        using var writer = new PackWriter(output, Sha, limits, physical);
        byte[] raw = [0, 0, 0];
        for (int i = 0; i <= count; ++i)
        {
            raw[0] = (byte)i;
            raw[1] = (byte)(i >> 8);
            raw[2] = (byte)(i >> 16);
            var input = PackInput.Raw(raw, Key(raw), limits);
            if (i == count)
            {
                Assert.False(writer.CanAppend(input));
                break;
            }
            Assert.True(writer.CanAppend(input));
            await writer.AppendAsync(input);
        }
        var expected = await writer.CompleteAsync();
        Assert.Equal(physical, output.Length);
        Assert.Equal(count, expected.FrameCount);
        Assert.InRange(writer.PeakMetadataBytes, count * 60, limits.MaxMetadataBytes);
        var tail = await PackReader.DiscoverTailAsync(output, limits);
        Assert.Equal(3_932_160, tail.IndexBytes);
        var verified = await PackReader.VerifyAsync(output, limits, expected);
        Assert.Equal(168 + 64 * count, verified.Index.MetadataBytes);
        Assert.Equal(64L + 3 * (count - 1), verified.Index.At(count - 1).Offset);
        Assert.Equal(count - 1, verified.Index.At(count - 1).Ordinal);
        Assert.Equal(Key([255, 255, 0]), verified.Index.At(count - 1).Key);
        await Assert.ThrowsAsync<PackLimitException>(() =>
            PackReader.OpenIndexAsync(output, limits with { MaxFrames = count - 1 }));
        await Assert.ThrowsAsync<PackLimitException>(() =>
            PackReader.OpenIndexAsync(output, limits with { MaxIndexBytes = 60 * count - 1 }));
    }

    [Fact]
    public async Task EachAggregateAdmissionLimitRollsBackExistingReservations()
    {
        var quota = new PackSetLimits
        {
            MaxPacks = 2, MaxPhysicalBytes = 462, MaxIndexBytes = 120, MaxDecodedBytes = 6, MaxLocations = 2
        };
        var options = new PackIngestOptions { Budget = quota, TargetBytes = 231, MaxOccurrences = 2, MaxLogicalBytes = 6 };
        foreach (var reduced in new[]
        {
            options with { Budget = quota with { MaxPacks = 1 } },
            options with { Budget = quota with { MaxLocations = 1 } },
            options with { Budget = quota with { MaxPhysicalBytes = 461 } },
            options with { Budget = quota with { MaxIndexBytes = 119 } },
            options with { Budget = quota with { MaxDecodedBytes = 5 } },
            options with { MaxOccurrences = 1 }, options with { MaxLogicalBytes = 5 }
        })
        {
            using var batch = new PackIngest(_root, reduced);
            await batch.AppendAsync("abc"u8.ToArray(), Key("abc"u8));
            Assert.Equal(231, batch.ReservedBytes);
            await Assert.ThrowsAsync<PackLimitException>(async () =>
                await batch.AppendAsync("def"u8.ToArray(), Key("def"u8)));
            Assert.Equal(0, batch.ReservedBytes);
            Assert.Empty(Directory.GetFiles(_root));
        }
    }

    [Fact]
    public async Task DecodedWorkForcesRotationIndependentlyOfPhysicalCost()
    {
        byte[] a = new byte[4096], b = new byte[4097];
        foreach (int cap in new[] { 8192, 8193, 8194 })
        {
            var options = new PackIngestOptions
            {
                Pack = Limits with { MaxDecodedBytes = cap }, CompressionLevel = 1, TargetBytes = 1024
            };
            using var batch = new PackIngest(_root, options);
            await batch.AppendAsync(a, Key(a));
            await batch.AppendAsync(b, Key(b));
            await batch.AppendAsync(a, Key(a));
            var result = await batch.CompleteAsync();
            Assert.Equal(cap < 8193 ? 2 : 1, result.Packs.Count);
            Assert.Equal(8193, result.UniqueRawBytes);
            Assert.Equal(12289, result.Sequence.LogicalBytes);
            Assert.True(result.PhysicalBytes < options.TargetBytes);
        }
    }

    [Fact]
    public async Task LedgerTracksExactStoredLengthAcrossPhysicalBoundary()
    {
        byte[] a = new byte[4096], b = new byte[4097];
        using var encoder = new PackEncoder(Limits, 3);
        int stored = encoder.Prepare(a, Key(a)).StoredLength + encoder.Prepare(b, Key(b)).StoredLength;
        foreach (int delta in new[] { -1, 0, 1 })
        {
            int target = 168 + 120 + stored + delta;
            var options = new PackIngestOptions
            {
                Pack = Limits with { MaxPhysicalBytes = target }, CompressionLevel = 3, TargetBytes = target
            };
            using var batch = new PackIngest(_root, options);
            await batch.AppendAsync(a, Key(a));
            await batch.AppendAsync(b, Key(b));
            long charged = batch.ReservedBytes;
            var result = await batch.CompleteAsync();
            Assert.Equal(delta < 0 ? 2 : 1, result.Packs.Count);
            Assert.Equal(stored, result.StoredBytes);
            Assert.Equal(168 * result.Packs.Count + 120 + stored, charged);
            Assert.Equal(charged, result.PhysicalBytes);
            Assert.Equal(0, batch.ReservedBytes);
        }
    }

    [Fact]
    public async Task CancelAfterPartialInputAndConcurrentUseNeverResurrectWriter()
    {
        using var cancel = new CancellationTokenSource();
        using var output = new MemoryStream();
        using var writer = new PackWriter(output, Sha, Limits, 4096);
        using var blocked = new AwaitingInput();
        var append = writer.AppendRawAsync(blocked, Key("abc"u8), 3, cancel.Token).AsTask();
        Assert.Equal(65, output.Length);
        await Assert.ThrowsAsync<InvalidOperationException>(async () =>
            await writer.AppendAsync(PackInput.Raw("b"u8.ToArray(), Key("b"u8), Limits)));
        await Assert.ThrowsAsync<InvalidOperationException>(() => writer.CompleteAsync());
        Assert.Throws<InvalidOperationException>(writer.Dispose);
        cancel.Cancel();
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => append);
        await Assert.ThrowsAsync<InvalidOperationException>(() => writer.CompleteAsync());
        Assert.Equal(0, writer.FrameCount);
    }

    private sealed class AwaitingInput() : MemoryStream("a"u8.ToArray())
    {
        public override async ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default)
        {
            if (Position == Length)
            {
                await Task.Delay(Timeout.Infinite, cancellationToken);
            }
            return await base.ReadAsync(buffer, cancellationToken);
        }
    }

    public void Dispose() => Directory.Delete(_root, recursive: true);
}
