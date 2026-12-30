using ChunkShift.Primitives;
using ChunkShift.Repository.Packs;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Packs;

public sealed class PackIngestTests : IDisposable
{
    private readonly string _root = Directory.CreateTempSubdirectory("pack-v1-").FullName;

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task ScanRestoreDeleteDerivedIndexAndRebuild(bool blake)
    {
        var suite = blake ? Blake : Sha;
        var source = new byte[2 * 1024 * 1024 + 1];
        new Random(144).NextBytes(source);
        using var session = new PackIngest(_root, new() { TargetBytes = 256 * 1024 });
        using var stream = new MemoryStream(source);
        await session.ScanAsync(stream, suite);
        stream.Position = 0;
        await session.ScanAsync(stream, suite);
        Assert.Empty(Directory.GetFiles(_root, "*.pack"));
        var result = await session.CompleteAsync();
        Assert.True(result.Packs.Count > 1);
        Assert.Equal(source.Length, result.UniqueRawBytes);
        Assert.Equal(source.Length, result.StoredBytes);
        Assert.Equal(2 * source.Length, result.Sequence.LogicalBytes);
        Assert.Equal(2 * result.Sequence.UniqueChunks, result.Sequence.Count);
        Assert.Equal(0, session.ReservedBytes);
        Assert.Empty(Directory.GetFiles(_root, "*.tmp"));

        var derived = Path.Combine(_root, "derived.index");
        await File.WriteAllLinesAsync(derived, result.Locations.Select(l => l.ToString()));
        File.Delete(derived);
        string[] candidates = Directory.GetFiles(_root, "*.pack");
        var rebuilt = await PackRebuilder.RebuildAsync(candidates, Limits, new());
        Assert.Equal(result.PhysicalBytes, rebuilt.PhysicalBytes);
        Assert.Equal(60L * result.Sequence.UniqueChunks, rebuilt.IndexBytes);
        Assert.Equal(result.Locations.OrderBy(x => x.Frame.Key.ChunkId.ToString(), StringComparer.Ordinal),
            rebuilt.Locations.OrderBy(x => x.Frame.Key.ChunkId.ToString(), StringComparer.Ordinal));
        var lookup = rebuilt.Locations.ToDictionary(l => l.Frame.Key);
        using var restored = new MemoryStream();
        foreach (var item in result.Sequence.GetOccurrences())
        {
            var location = lookup[item.Key];
            using var file = File.OpenRead(Path.Combine(_root, $"{location.PackId.Value.ToHexLower()}.pack"));
            var index = await PackReader.OpenIndexAsync(file, Limits);
            Assert.Equal(location.Frame, index.At(location.Frame.Ordinal));
            Assert.Equal(restored.Position, item.Offset);
            restored.Write(await index.ReadVerifiedFrameAsync(item.Key, item.Length));
        }
        Assert.Equal(source.Concat(source), restored.ToArray());
    }

    [Fact]
    public async Task ExactQuotaDedupAcrossActiveAndSealedPacksAndSuites()
    {
        var options = new PackIngestOptions
        {
            TargetBytes = 231,
            MaxOccurrences = 5,
            MaxLogicalBytes = 15,
            Budget = new() { MaxPacks = 3, MaxLocations = 3, MaxIndexBytes = 180, MaxPhysicalBytes = 693, MaxDecodedBytes = 9 }
        };
        using var session = new PackIngest(_root, options);
        var abc = "abc"u8.ToArray();
        var xyz = "xyz"u8.ToArray();
        await session.AppendAsync(abc, Key(abc));
        await session.AppendAsync(abc, Key(abc));
        Assert.Equal(231, session.ReservedBytes);
        await session.AppendAsync(xyz, Key(xyz));
        await session.AppendAsync(abc, Key(abc));
        Assert.Equal(462, session.ReservedBytes);
        await session.AppendAsync(abc, Key(abc, Blake));
        Assert.Equal(693, session.ReservedBytes);
        var result = await session.CompleteAsync();
        Assert.Equal(3, result.Packs.Count);
        Assert.Equal(5, result.Sequence.Count);
        Assert.Equal(15, result.Sequence.LogicalBytes);
        Assert.Equal(9, result.UniqueRawBytes);
        Assert.Equal(693, result.PhysicalBytes);
        Assert.Equal(0, session.ReservedBytes);
    }

    [Fact]
    public async Task EmptyScannerDoesNotCreatePackButEmptyObjectCanBeStored()
    {
        using var scan = new PackIngest(_root, new());
        await scan.ScanAsync(Stream.Null, Sha);
        Assert.Empty((await scan.CompleteAsync()).Paths);
        using var pack = new PackIngest(_root, new());
        await pack.AppendAsync(ReadOnlyMemory<byte>.Empty, Key([]));
        var result = await pack.CompleteAsync();
        Assert.Equal(228, Assert.Single(result.Packs).PhysicalBytes);
    }

    [Theory]
    [InlineData("bad")]
    [InlineData("abc!")]
    public async Task ConflictingClaimAbortsAllOwnedFiles(string bad)
    {
        using var batch = new PackIngest(_root, new() { TargetBytes = 228 });
        byte[] abc = "abc"u8.ToArray();
        await batch.AppendAsync(abc, Key(abc));
        await batch.AppendAsync("xyz"u8.ToArray(), Key("xyz"u8));
        await Assert.ThrowsAsync<InvalidDataException>(async () =>
            await batch.AppendAsync(System.Text.Encoding.ASCII.GetBytes(bad), Key(abc)));
        Assert.Empty(Directory.GetFiles(_root));
        Assert.Equal(0, batch.ReservedBytes);
        await Assert.ThrowsAsync<InvalidOperationException>(() => batch.CompleteAsync());
    }

    [Fact]
    public async Task CreateCollisionRetainsUncertainCreditAndForeignFile()
    {
        using var batch = new PackIngest(_root, new(), (point, path) =>
        {
            if (point == PackBoundary.BeforeCreate)
            {
                File.WriteAllText(path, "foreign");
            }
        });
        await Assert.ThrowsAsync<IOException>(async () => await batch.AppendAsync("a"u8.ToArray(), Key("a"u8)));
        Assert.Equal(1, batch.UncertainFiles);
        Assert.Equal(229, batch.ReservedBytes);
        Assert.Equal("foreign", File.ReadAllText(Assert.Single(Directory.GetFiles(_root))));
    }

    [Fact]
    public async Task SuiteRotationDedicatedAndAppendAfterActiveRead()
    {
        using var batch = new PackIngest(_root, new() { TargetBytes = 400 });
        byte[] large = new byte[256];
        await batch.AppendAsync(large, Key(large));
        await batch.AppendAsync("a"u8.ToArray(), Key("a"u8));
        await batch.AppendAsync("a"u8.ToArray(), Key("a"u8));
        await batch.AppendAsync("b"u8.ToArray(), Key("b"u8));
        await batch.AppendAsync("c"u8.ToArray(), Key("c"u8, Blake));
        var result = await batch.CompleteAsync();
        Assert.Collection(result.Packs, p => Assert.Equal(1, p.FrameCount),
            p => Assert.Equal(2, p.FrameCount), p => Assert.Equal(1, p.FrameCount));
        Assert.Equal(484, result.Packs[0].PhysicalBytes);
    }

    [Fact]
    public async Task ConcurrentProducersConvergeBeforePackingAndConflictCannotReplaceInstalledFile()
    {
        var payload = new byte[65537];
        new Random(133).NextBytes(payload);
        var key = Key(payload, Blake);
        string stages = Path.Combine(_root, "stages");
        using var session = new IngestSession(stages, payload.Length, payload.Length * 8, 8, 8);
        var requests = Enumerable.Range(0, 8)
            .Select(_ => new IngestRequest(new MemoryStream(payload), key, payload.Length)).ToArray();
        try
        {
            await session.IngestAsync(requests);
        }
        finally
        {
            foreach (var item in requests) item.Source.Dispose();
        }
        var winner = Assert.Single(session.GetEntries());
        using var source = session.OpenRead(winner.Key);
        var raw = new byte[payload.Length];
        await source.ReadExactlyAsync(raw);
        using var batch = new PackIngest(_root, new());
        await batch.AppendAsync(raw, winner.Key);
        var result = await batch.CompleteAsync();
        var path = Assert.Single(result.Paths);
        using var conflict = new PackIngest(_root, new());
        raw[0] ^= 1;
        await Assert.ThrowsAsync<InvalidDataException>(async () => await conflict.AppendAsync(raw, key));
        using var installed = File.OpenRead(path);
        var verified = await PackReader.VerifyAsync(installed, Limits, result.Packs[0]);
        Assert.Equal(payload, await verified.Index.ReadVerifiedFrameAsync(key));
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task CancellingDuplicateOfCompressedFrameReleasesEveryReservation(bool sealedSource)
    {
        byte[] raw = new byte[4096];
        var key = Key(raw, Sha);
        using var session = new PackIngest(_root, new() { CompressionLevel = 3 });
        await session.AppendAsync(raw, key);
        Assert.InRange(session.ReservedBytes, 229, raw.Length);
        if (sealedSource)
        {
            await session.AppendAsync(raw, Key(raw, Blake));
        }
        long reserved = session.ReservedBytes;
        await session.AppendAsync(raw, key);
        Assert.Equal(reserved, session.ReservedBytes);
        Assert.Equal(sealedSource ? 2 : 1, session.CompressionAttempts);
        var cancelled = new CancellationToken(canceled: true);
        await Assert.ThrowsAnyAsync<OperationCanceledException>(async () =>
            await session.AppendAsync(raw, key, cancelled));
        Assert.Equal(0, session.ReservedBytes);
        Assert.Empty(Directory.GetFiles(_root));
        await Assert.ThrowsAsync<InvalidOperationException>(() => session.CompleteAsync());
    }

    public void Dispose() => Directory.Delete(_root, recursive: true);
}
