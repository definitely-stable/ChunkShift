using ChunkShift.Repository.Packs;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Packs;

public sealed class PackRecoveryTests : IDisposable
{
    private readonly string _root = Directory.CreateTempSubdirectory("pack-rebuild-").FullName;

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task RepackExactRepresentationsWithoutCodecAndRebuildFromReplacement(bool blake)
    {
        var suite = blake ? Blake : Sha;
        var activity = new PackCodecActivity();
        var limits = Limits with { Activity = activity };
        using var session = new PackIngest(_root, new() { Pack = limits, CompressionLevel = 3 });
        byte[] raw = "abc"u8.ToArray();
        byte[] zstd = new byte[4096];
        await session.AppendAsync(raw, Key(raw, suite));
        await session.AppendAsync(zstd, Key(zstd, suite));
        var origin = await session.CompleteAsync();
        var descriptor = Assert.Single(origin.Packs);
        using var source = File.OpenRead(Assert.Single(origin.Paths));
        var beforeSourceVerify = activity.DecoderCalls;
        var verified = await PackReader.VerifyAsync(source, limits, descriptor, prepareCopy: true);
        Assert.Equal(beforeSourceVerify + 1, activity.DecoderCalls);
        long reads = activity.DecoderCalls, writes = activity.EncoderCalls;
        Assert.True(writes > 0);
        string replacement = Path.Combine(_root, "replacement.pack");
        PackDescriptor fresh;
        using (var output = File.Create(replacement))
        using (var writer = new PackWriter(output, suite, limits, 4096))
        {
            await verified.CopyFrameAsync(1, writer);
            await verified.CopyFrameAsync(0, writer);
            fresh = await writer.CompleteAsync();
        }
        Assert.Equal(2, verified.CopiedFrames);
        Assert.Equal(origin.StoredBytes, verified.CopiedStoredBytes);
        Assert.Equal(reads, activity.DecoderCalls);
        Assert.Equal(writes, activity.EncoderCalls);
        Assert.NotEqual(descriptor.PackId, fresh.PackId);
        Assert.NotEqual(descriptor.PackDigest, fresh.PackDigest);
        using var result = File.OpenRead(replacement);
        var checkedPack = await PackReader.VerifyAsync(result, limits, fresh);
        Assert.Equal(reads + 1, activity.DecoderCalls);
        for (int i = 0; i < 2; i++)
        {
            var old = verified.Index.At(i);
            var moved = checkedPack.Index.At(1 - i);
            Assert.Equal(old with { Offset = moved.Offset, Ordinal = 1 - i }, moved);
            Assert.NotEqual(old.Offset, moved.Offset);
            source.Position = old.Offset;
            result.Position = moved.Offset;
            var a = new byte[old.StoredLength];
            var b = new byte[moved.StoredLength];
            await source.ReadExactlyAsync(a);
            await result.ReadExactlyAsync(b);
            Assert.Equal(a, b);
        }
        var rebuilt = await PackRebuilder.RebuildAsync([replacement], limits, new());
        Assert.Equal(fresh, Assert.Single(rebuilt.Packs));
        Assert.Equal(checkedPack.Index.At(0), rebuilt.Locations[0].Frame);
        Assert.Equal(checkedPack.Index.At(1), rebuilt.Locations[1].Frame);
    }

    [Fact]
    public async Task ChangedCopySourceWrongSuiteAndUnboundVerificationAreRefused()
    {
        var (bytes, descriptor) = await BuildAsync(Sha, "abc"u8.ToArray());
        using var source = new MemoryStream(bytes);
        using var output = new MemoryStream();
        using var writer = new PackWriter(output, Sha, Limits, 4096);
        using var other = new MemoryStream();
        using var incompatible = new PackWriter(other, Blake, Limits, 4096);
        await Assert.ThrowsAsync<ArgumentException>(() => PackReader.VerifyAsync(source, Limits, prepareCopy: true));
        var observed = await PackReader.VerifyAsync(source, Limits);
        await Assert.ThrowsAsync<InvalidOperationException>(async () => await observed.CopyFrameAsync(0, writer));
        var trusted = await PackReader.VerifyAsync(source, Limits, descriptor, true);
        await Assert.ThrowsAsync<InvalidOperationException>(async () => await trusted.CopyFrameAsync(0, incompatible));
        Assert.Throws<InvalidDataException>(() => PackInput.Transfer(trusted, 0, "abd"u8.ToArray()));
        bytes[64] ^= 1;
        await Assert.ThrowsAsync<InvalidDataException>(async () => await trusted.CopyFrameAsync(0, writer));
        Assert.Equal(0, output.Length);
        Assert.Equal(0, trusted.CopiedFrames);
        Assert.Equal(0, other.Length);
    }

    [Fact]
    public async Task AlternativeLocationsArePreservedWithoutAdoptingOrphans()
    {
        var data = new byte[65000];
        var key = Key(data);
        using var a = new PackIngest(_root, new());
        using var b = new PackIngest(_root, new() { CompressionLevel = 1 });
        await a.AppendAsync(data, key);
        await a.AppendAsync(data, Key(data, Blake));
        await b.AppendAsync("abc"u8.ToArray(), Key("abc"u8));
        await b.AppendAsync(data, key);
        var first = await a.CompleteAsync();
        var second = await b.CompleteAsync();
        string[] paths = [.. first.Paths, .. second.Paths];
        var log = first.Locations.Concat(second.Locations).ToArray();
        var index = Path.Combine(_root, "derived.index");
        await File.WriteAllLinesAsync(index, log.Select(f => f.ToString()));
        File.Delete(index);
        var orphan = Path.Combine(_root, "orphan.tmp");
        await File.WriteAllBytesAsync(orphan, await File.ReadAllBytesAsync(first.Paths[0]));
        var rebuilt = await PackRebuilder.RebuildAsync(paths, Limits, new());
        var reversed = await PackRebuilder.RebuildAsync(paths.Reverse(), Limits, new());
        Assert.Equal(rebuilt.Packs.ToArray(), reversed.Packs.ToArray());
        Assert.Equal(rebuilt.Locations.ToArray(), reversed.Locations.ToArray());
        var sorted = log.OrderBy(item => item.PackId.Value.ToHexLower(), StringComparer.Ordinal)
            .ThenBy(item => item.Frame.Ordinal);
        Assert.Equal(sorted, rebuilt.Locations);
        var copies = rebuilt.Locations.Where(l => l.Frame.Key == key).ToArray();
        Assert.Equal(2, copies.Length);
        Assert.NotEqual(copies[0].Frame.Encoding, copies[1].Frame.Encoding);
        Assert.NotEqual(copies[0].Frame.StoredLength, copies[1].Frame.StoredLength);
        Assert.NotEqual(copies[0].Frame.Offset, copies[1].Frame.Offset);
        Assert.Equal(copies[0].Frame.RawLength, copies[1].Frame.RawLength);
        await Assert.ThrowsAsync<ArgumentException>(() => PackRebuilder.RebuildAsync([.. paths, orphan], Limits, new()));
        var alias = Path.Combine(_root, "alias.pack");
        File.Copy(orphan, alias);
        await Assert.ThrowsAsync<InvalidDataException>(() => PackRebuilder.RebuildAsync([.. paths, alias], Limits, new()));

        Corrupt(copies[0]);
        Assert.Equal(data, await ReadAnyAsync());
        await Assert.ThrowsAsync<InvalidDataException>(() => PackRebuilder.RebuildAsync(paths, Limits, new()));
        Corrupt(copies[1]);
        await Assert.ThrowsAsync<InvalidDataException>(ReadAnyAsync);

        // Deliberately a test-only choice over two known candidates, no planner or catalog.
        string PathOf(RebuiltLocation copy) => Path.Combine(_root, copy.PackId.Value.ToHexLower() + ".pack");

        void Corrupt(RebuiltLocation copy)
        {
            using var file = File.Open(PathOf(copy), FileMode.Open, FileAccess.ReadWrite);
            file.Position = copy.Frame.Offset;
            int value = file.ReadByte();
            file.Position = copy.Frame.Offset;
            file.WriteByte((byte)(value ^ 1));
        }

        async Task<byte[]> ReadAnyAsync()
        {
            foreach (var copy in copies)
            {
                using var file = File.OpenRead(PathOf(copy));
                var pack = await PackReader.OpenIndexAsync(file, Limits);
                try
                {
                    return await pack.ReadVerifiedFrameAsync(key, data.Length);
                }
                catch (InvalidDataException)
                {
                    // This copy is invalid. No bytes have been returned.
                }
            }
            throw new InvalidDataException("No valid copy.");
        }
    }

    [Fact]
    public async Task AggregateLimitsChargeEveryCopyAtItsActualCost()
    {
        using var batch = new PackIngest(_root, new() { TargetBytes = 228, CompressionLevel = 3 });
        await batch.AppendAsync(new byte[5000], Key(new byte[5000]));
        await batch.AppendAsync("abc"u8.ToArray(), Key("abc"u8));
        var result = await batch.CompleteAsync();
        var exact = new PackSetLimits
        {
            MaxPacks = 2, MaxPhysicalBytes = result.PhysicalBytes, MaxDecodedBytes = result.UniqueRawBytes,
            MaxIndexBytes = 120, MaxLocations = 2
        };
        var rebuilt = await PackRebuilder.RebuildAsync(result.Paths, Limits, exact);
        Assert.Equal(result.UniqueRawBytes, rebuilt.DecodedBytes);
        foreach (var budget in new[]
        {
            exact with { MaxPacks = 1 }, exact with { MaxPhysicalBytes = result.PhysicalBytes - 1 },
            exact with { MaxIndexBytes = 119 }, exact with { MaxLocations = 1 },
            exact with { MaxDecodedBytes = result.UniqueRawBytes - 1 }
        })
        {
            await Assert.ThrowsAsync<PackLimitException>(() => PackRebuilder.RebuildAsync(result.Paths, Limits, budget));
        }
    }

    public void Dispose() => Directory.Delete(_root, recursive: true);
}
