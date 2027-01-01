using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Collection;

public sealed class RetentionTests : IDisposable
{
    private readonly string _parent = Directory.CreateTempSubdirectory("retention-").FullName;
    private readonly byte[] _shared = new byte[2048];
    private readonly byte[] _single = [1, 2, 3];
    private string Root => Path.Combine(_parent, "managed");
    public void Dispose() => Directory.Delete(_parent, true);

    private async Task<PackDescriptor> WriteAsync(params byte[][] data)
    {
        using var session = new PackIngest(Root, new());
        foreach (var bytes in data) await session.AppendAsync(bytes, Key(bytes));
        return Assert.Single((await session.CompleteAsync()).Packs);
    }

    private async Task<(RepositoryStore Store, RepositoryHead Old, RepositoryHead Current)> SeedAsync(
        TimeSpan grace = default, int keep = 1)
    {
        PublicationFiles.CreateCollectible(Root, grace, keep);
        var store = new RepositoryStore(Root);
        var first = await WriteAsync(_shared);
        var second = await WriteAsync(_shared);
        var standalone = await WriteAsync(_single);
        var old = (await store.PublishAsync("main", null, [first, second, standalone])).Head;
        Assert.Equal(old, (await store.RepackAsync(old, runKeys: 1)).Head);
        await Assert.ThrowsAsync<InvalidOperationException>(() => store.RepackAsync(old, manifestsOnly: true));
        var result = await store.RepackAsync(old, collapseAlternates: true, runKeys: 1);
        Assert.Equal(2, result.LiveKeys);
        Assert.Equal(3, result.Packs.Sum(p => p.LiveFrames));
        Assert.Equal(2, result.Packs.Sum(p => p.SelectedFrames));
        Assert.Equal(0, result.CopiedFrames);
        using var current = store.Open("main");
        Assert.Single(current.Locate(Key(_shared)));
        Assert.Equal(_single, await current.ReadAsync(Key(_single), _single.Length));
        Assert.Equal(_shared, await current.ReadAsync(Key(_shared), _shared.Length));
        return (store, old, result.Head);
    }

    [Fact]
    public async Task LifetimePinsFenceRemovalAcrossStoresAndReleasesPermitRetry()
    {
        var (store, old, current) = await SeedAsync();
        var ticket = store.Retire(old);
        var other = new RepositoryStore(Root);
        using (var view = other.Open(old))
        {
            await Assert.ThrowsAnyAsync<IOException>(() => store.SweepAsync(ticket));
            Assert.Equal(2, view.Locate(Key(_shared)).Length);
            await view.VerifyAsync();
        }
        using (var snapshot = new VerifiedRepositorySnapshot(Root, "main", new()))
        {
            Assert.Equal(current, snapshot.Head);
            await Assert.ThrowsAnyAsync<IOException>(() => store.SweepAsync(ticket));
        }
        using (other.BeginWriter())
            await Assert.ThrowsAnyAsync<IOException>(() => store.SweepAsync(ticket));
        var staged = await WriteAsync(_shared, _single);
        Assert.Equal(1, await store.SweepAsync(ticket));
        Assert.Equal(0, await store.SweepAsync(ticket));
        // A staged object absent from every published root is never a victim.
        var published = await other.PublishAsync("main", current, [staged]);
        using var verified = store.Open(published.Head);
        await verified.VerifyAsync();
        Assert.Equal(2, verified.Locate(Key(_single)).Length);
    }

    [Fact]
    public async Task StaleTicketCannotUnlinkAReintroducedPack()
    {
        var (store, old, current) = await SeedAsync();
        var stale = store.Retire(old);
        PackDescriptor removed;
        using (var prior = store.Open(old))
        using (var next = store.Open(current))
            removed = Assert.Single(prior.Root.Packs.Except(next.Root.Packs));
        await store.PublishAsync("main", current, [removed]);
        await Assert.ThrowsAsync<PublicationConflictException>(() => store.SweepAsync(stale));
        Assert.Equal(0, await store.SweepAsync(store.Retire(old)));
        using var view = store.Open("main");
        await view.VerifyAsync();
        Assert.Equal(2, view.Locate(Key(_shared)).Length);
    }

    [Fact]
    public async Task HorizonProtectsPreviousRootUntilAnotherGenerationIsPublished()
    {
        var (store, old, current) = await SeedAsync(keep: 2);
        Assert.Equal(0, await store.SweepAsync(store.Retire(old)));
        using (var view = store.Open(old)) await view.VerifyAsync();
        await store.RebuildAsync("main", current);
        Assert.Equal(1, await store.SweepAsync(store.Retire(old)));
    }

    [Fact]
    public async Task AnonymousReaderGraceStartsAgainOnRestart()
    {
        var (store, old, current) = await SeedAsync(TimeSpan.FromDays(1));
        await Assert.ThrowsAsync<InvalidOperationException>(() => store.SweepAsync(store.Retire(old)));
        var reopened = new RepositoryStore(Root);
        await Assert.ThrowsAsync<InvalidOperationException>(() => reopened.SweepAsync(reopened.Retire(old)));
        Assert.Throws<PublicationConflictException>(() => reopened.Retire(current));
        using var view = store.Open(old);
        await view.VerifyAsync();
    }

    [Fact]
    public async Task CollectionNeverAdoptsAnExistingDirectoryOrSharesAnotherRef()
    {
        var legacy = new RepositoryStore(_parent);
        Assert.Throws<InvalidOperationException>(() => legacy.BeginWriter());
        Assert.ThrowsAny<IOException>(() => PublicationFiles.CreateCollectible(_parent, TimeSpan.Zero));
        PublicationFiles.CreateCollectible(Root, TimeSpan.Zero);
        var managed = new RepositoryStore(Root);
        await Assert.ThrowsAsync<InvalidOperationException>(() => managed.PublishAsync("other", null, []));
        Assert.Null(managed.Head("other"));
        var guard = Path.Combine(Root, "collection.guard");
        var data = File.ReadAllBytes(guard);
        data[8] ^= 1;
        await File.WriteAllBytesAsync(guard, data);
        Assert.Throws<InvalidDataException>(() => managed.BeginWriter());
    }

    [Fact]
    public async Task RepackMustRestartIfAnAppendWinsAfterStaging()
    {
        PublicationFiles.CreateCollectible(Root, TimeSpan.Zero);
        var other = new RepositoryStore(Root);
        var a = await WriteAsync(_shared);
        var b = await WriteAsync(_shared);
        var extra = await WriteAsync(_single);
        var first = await other.PublishAsync("main", null, [a, b]);
        var staged = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        using var release = new ManualResetEventSlim();
        var collector = new RepositoryStore(Root, checkpoint: point =>
        {
            if (point != PublicationPoint.RefStaged) return;
            staged.SetResult();
            if (!release.Wait(TimeSpan.FromSeconds(30))) throw new TimeoutException();
        });
        var attempt = Task.Run(() => collector.RepackAsync(first.Head, collapseAlternates: true));
        PublicationResult winner;
        try
        {
            await staged.Task.WaitAsync(TimeSpan.FromSeconds(30));
            winner = await other.PublishAsync("main", first.Head, [extra]);
        }
        finally { release.Set(); }
        await Assert.ThrowsAsync<PublicationConflictException>(() => attempt);
        Assert.Equal(winner.Head, other.Head("main"));
        using var view = other.Open("main");
        Assert.Equal(2, view.Locate(Key(_shared)).Length);
        Assert.Equal(_single, await view.ReadAsync(Key(_single), _single.Length));
        await view.VerifyAsync();
    }

    [Fact]
    public async Task SpillBudgetFailureCannotAdvanceRefOrLeavePrivateRuns()
    {
        var (store, _, current) = await SeedAsync();
        var restricted = new RepositoryStore(Root, new() { Index = new() { MaxTemporaryBytes = 100 } });
        // Two 34-byte runs fit. Their merged output must be charged before the inputs are released.
        await Assert.ThrowsAsync<IndexLimitException>(() => restricted.RepackAsync(current, runKeys: 1));
        Assert.Empty(Directory.GetDirectories(Root, "mark-*"));
        Assert.Equal(current, store.Head("main"));
        using var view = store.Open(current);
        await view.VerifyAsync();
    }

    [Fact]
    public async Task MoreThanOneSweepGroupLeavesExactlyOneVerifiedCopy()
    {
        PublicationFiles.CreateCollectible(Root, TimeSpan.Zero);
        var store = new RepositoryStore(Root);
        var packs = new List<PackDescriptor>();
        for (int i = 0; i < 34; ++i) packs.Add(await WriteAsync(_shared));
        var old = await store.PublishAsync("main", null, packs);
        await store.RepackAsync(old.Head, collapseAlternates: true, runKeys: 2);
        var ticket = store.Retire(old.Head);
        Assert.Equal(33, await store.SweepAsync(ticket));
        Assert.Equal(0, await store.SweepAsync(ticket));
        Assert.Throws<FileNotFoundException>(() => store.Open(old.Head));
        using var view = store.Open("main");
        Assert.Single(view.Locate(Key(_shared)));
        Assert.Equal(_shared, await view.ReadAsync(Key(_shared), _shared.Length));
        await view.VerifyAsync();
    }

    [Fact]
    public async Task EmptyRetryOrdersAnInterruptedLastDeletion()
    {
        var (_, old, current) = await SeedAsync();
        int synced = 0;
        var store = new RepositoryStore(Root, checkpoint: point =>
        {
            if (point == PublicationPoint.PackDeleted) throw new IOException("last unlink");
            if (point == PublicationPoint.SweepSynced) ++synced;
        });
        var ticket = store.Retire(old);
        await Assert.ThrowsAsync<IOException>(() => store.SweepAsync(ticket));
        Assert.Empty((await store.PlanSweepAsync(ticket)).Victims);
        Assert.Equal(0, synced);
        Assert.Equal(0, await store.SweepAsync(ticket));
        Assert.Equal(1, synced);
        using var view = store.Open(current);
        await view.VerifyAsync();
    }
}
