using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.Tests;

public sealed class CatalogPackSessionTests : IDisposable
{
    private readonly string _directory = Directory.CreateTempSubdirectory("verified-catalog-").FullName;
    private static readonly VerificationBudget Budget = new(8, 1 << 20);
    private static readonly HashSuiteId Sha = HashSuiteIds.Sha256V1;
    private static readonly byte[] Data = new byte[16384];

    public void Dispose() => Directory.Delete(_directory, recursive: true);

    private static ChunkObjectKey Key(byte[] bytes, HashSuiteId suite) => new(suite, ChunkDigest.Hash(suite, bytes));

    private async Task<PackDescriptor> WriteAsync(byte[] bytes, HashSuiteId suite)
    {
        using var session = new PackIngest(_directory, new() { CompressionLevel = 3 });
        await session.AppendAsync(bytes, Key(bytes, suite));
        return Assert.Single((await session.CompleteAsync()).Packs);
    }

    private Task<VerifiedPackSession> OpenAsync(PackDescriptor pack, RepositoryLimits policy,
        VerificationBudget? budget = null) =>
        VerifiedPackSession.OpenCatalogAsync(_directory, "main", pack.PackId, policy, budget ?? Budget);

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task CompressedHitRequiresTheSameRepresentationAndChargesBothBuffers(bool blake)
    {
        var suite = blake ? HashSuiteIds.Blake3256V1 : Sha;
        var activity = new PackCodecActivity();
        var limits = new RepositoryLimits { Index = new() { Pack = new() { Activity = activity } } };
        var pack = await WriteAsync(Data, suite);
        var key = Key(Data, suite);
        var store = new RepositoryStore(_directory, limits);
        var published = await store.PublishAsync("main", null, [pack]);
        var frame = Assert.Single(store.Open("main").Locate(key)).Frame;
        Assert.Equal(PackEncoding.ZstdSingleChunk, frame.Encoding);
        int charge = frame.StoredLength + Data.Length;
        using var session = await OpenAsync(pack, limits, new(1, charge));
        Assert.Equal(published.Head.Id.Value, session.Generation);
        Assert.Equal(pack.PackId.Value, session.PackId);
        Assert.Equal(pack.PackDigest.Value, session.PackDigest);
        long opened = activity.DecoderCalls;
        var one = await session.ReadAsync(key, Data.Length);
        Assert.Equal(Data, one);
        Assert.Equal(opened + 1, activity.DecoderCalls);
        one[0] = 1;
        var two = await session.ReadAsync(key, Data.Length);
        Assert.Equal(Data, two);
        two[1] = 2;
        Assert.Equal(Data, await session.ReadAsync(key, Data.Length));
        Assert.Equal(opened + 1, activity.DecoderCalls);
        Assert.Equal(charge, session.RetainedBytes);
        Assert.Equal(Data.Length, session.VerifiedBytes);
        Assert.Equal(2 * Data.Length, session.AvoidedBytes);
        await session.ScrubAsync();
        Assert.Equal(opened + 2, activity.DecoderCalls);

        using var tooSmall = await OpenAsync(pack, limits, new(1, charge - 1));
        await tooSmall.ReadAsync(key, Data.Length);
        await tooSmall.ReadAsync(key, Data.Length);
        Assert.Equal(0, tooSmall.Count);
        Assert.Equal(2 * Data.Length, tooSmall.VerifiedBytes);
    }

    [Fact]
    public async Task ActiveDirectCopiesDoNotShareProofsAcrossPacksOrGenerations()
    {
        var store = new RepositoryStore(_directory);
        var first = await WriteAsync(Data, Sha);
        var second = await WriteAsync(Data, Sha);
        var key = Key(Data, Sha);
        var initial = await store.PublishAsync("main", null, [first]);
        using var old = await OpenAsync(first, new());
        await old.ReadAsync(key, Data.Length);
        await Assert.ThrowsAsync<KeyNotFoundException>(() => OpenAsync(second, new()));
        var appended = await store.PublishAsync("main", initial.Head, [second]);
        Assert.Equal(2, store.Open("main").Locate(key).Length);
        using var next = await OpenAsync(first, new());
        using var other = await OpenAsync(second, new());
        Assert.Equal(appended.Head.Id.Value, next.Generation);
        Assert.NotEqual(old.Generation, next.Generation);
        Assert.NotEqual(other.PackId, next.PackId);
        await next.ReadAsync(key, Data.Length);
        await other.ReadAsync(key, Data.Length);
        Assert.Equal(0, next.Hits);
        Assert.Equal(0, other.Hits);
        await store.RebuildAsync("main", appended.Head);
        using var rebuilt = await OpenAsync(first, new());
        Assert.NotEqual(next.Generation, rebuilt.Generation);
        Assert.Equal(Data, await rebuilt.ReadAsync(key, Data.Length));
        Assert.Equal(0, rebuilt.Hits);
        Assert.Equal(Data, await old.ReadAsync(key, Data.Length));
        Assert.Equal(1, old.Hits);
    }

    [Fact]
    public async Task ActiveRawLookupMustSelectThisPackAndRespectLimits()
    {
        byte[] raw = [1, 2, 3];
        var first = await WriteAsync(raw, Sha);
        var second = await WriteAsync(Data, Sha);
        var store = new RepositoryStore(_directory);
        await store.PublishAsync("main", null, [first, second]);
        var key = Key(raw, Sha);
        Assert.Equal(PackEncoding.Raw, Assert.Single(store.Open("main").Locate(key)).Frame.Encoding);
        using var session = await OpenAsync(first, new());
        await session.ReadAsync(key, raw.Length);
        Assert.Equal(raw, await session.ReadAsync(key, raw.Length));
        Assert.Equal(1, session.Hits);
        await Assert.ThrowsAsync<KeyNotFoundException>(() => session.ReadAsync(Key(Data, Sha), Data.Length).AsTask());
        Assert.True(session.IsClosed);
        using var capped = await OpenAsync(second, new() { Index = new() { Pack = new() { MaxMaterializedBytes = 2 } } });
        await Assert.ThrowsAsync<PackLimitException>(() => capped.ReadAsync(Key(Data, Sha), Data.Length).AsTask());
        Assert.Equal(0, capped.Count);
    }

    [Fact]
    public async Task ChangedZstdDictionaryFlagCannotInheritAHit()
    {
        var pack = await WriteAsync(Data, Sha);
        var store = new RepositoryStore(_directory);
        await store.PublishAsync("main", null, [pack]);
        var key = Key(Data, Sha);
        var frame = Assert.Single(store.Open("main").Locate(key)).Frame;
        Assert.Equal(PackEncoding.ZstdSingleChunk, frame.Encoding);
        string path = Path.Combine(_directory, pack.PackId.Value.ToHexLower() + ".pack");
        using var session = await OpenAsync(pack, new());
        await session.ReadAsync(key, Data.Length);
        if (OperatingSystem.IsWindows())
        {
            Assert.ThrowsAny<IOException>(() => File.OpenHandle(path, FileMode.Open, FileAccess.Write, FileShare.ReadWrite));
            return;
        }
        using var writer = File.OpenHandle(path, FileMode.Open, FileAccess.ReadWrite, FileShare.ReadWrite);
        byte[] flag = new byte[1];
        Assert.Equal(1, RandomAccess.Read(writer, flag, frame.Offset + 4));
        flag[0] |= 1;
        RandomAccess.Write(writer, flag, frame.Offset + 4);
        await Assert.ThrowsAsync<InvalidDataException>(() => session.ReadAsync(key, Data.Length).AsTask());
        Assert.True(session.IsClosed);
        Assert.Equal(0, session.Count);
    }
}
