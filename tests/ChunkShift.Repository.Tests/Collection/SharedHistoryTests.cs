using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Collection;

public sealed class SharedHistoryTests : IDisposable
{
    private readonly string _parent = Directory.CreateTempSubdirectory("gc-history-").FullName;
    private string Root => Path.Combine(_parent, "store");
    private int _visits;
    public void Dispose() => Directory.Delete(_parent, recursive: true);

    private RepositoryStore Store() => new(Root, checkpoint: point =>
    {
        if (point == PublicationPoint.HistoryVerified) ++_visits;
    });

    // Simulate existing pinned refs in an offline fixture before opening clients.
    private void Alias(string name, RepositoryHead head) =>
        File.WriteAllBytes(Path.Combine(Root, $"ref-{name}.head"), CatalogGeneration.EncodeRef(name, head));

    private async Task<RepositoryHead> SeedAsync(RepositoryStore store)
    {
        var packs = new List<PackDescriptor>();
        byte[] content = [17, 29];
        for (int i = 0; i < 2; i++)
        {
            using var ingest = new PackIngest(Root, new());
            await ingest.AppendAsync(content, Key(content));
            packs.Add(Assert.Single((await ingest.CompleteAsync()).Packs));
        }
        return (await store.PublishAsync("main", null, packs)).Head;
    }

    [Theory]
    [InlineData(2, 3, 1)]
    [InlineData(3, 4, 0)]
    [InlineData(int.MaxValue, 4, 0)]
    public async Task StaggeredHeadsProtectUnionOfWindowsRegardlessOfRefOrder(int keep, int visits, int removed)
    {
        PublicationFiles.CreateCollectible(Root, TimeSpan.Zero, ["main", "a", "z"], keep);
        var store = Store();
        var first = await SeedAsync(store);
        var second = (await store.RepackAsync(first, collapseAlternates: true)).Head;
        var third = (await store.RebuildAsync("main", second)).Head;
        var fourth = (await store.RebuildAsync("main", third)).Head;
        Alias("a", third);
        Alias("z", fourth);
        var ticket = store.Retire(first);
        Assert.Equal(removed, await store.SweepAsync(ticket));
        Assert.Equal(visits, _visits);
        Assert.Equal(0, await store.SweepAsync(ticket));
        Assert.Equal(2 * visits, _visits); // No trust across attempts.
        using var retained = store.Open(keep == 2 ? second : first);
        await retained.VerifyAsync();
    }

    [Fact]
    public async Task DistinctForksWithIdenticalRootVerifyBothProjectionsAndOneSharedParent()
    {
        PublicationFiles.CreateCollectible(Root, TimeSpan.Zero, ["main", "fork"], 2);
        var store = Store();
        var first = await SeedAsync(store);
        Alias("fork", first);
        var left = (await store.RebuildAsync("main", first)).Head;
        var right = (await store.RebuildAsync("fork", first)).Head;
        Assert.NotEqual(left, right);
        var ticket = store.Retire(first);
        Assert.Equal(0, await store.SweepAsync(ticket));
        Assert.Equal(3, _visits);
        string segment;
        using (var a = store.Open(left))
        using (var b = store.Open(right))
        {
            Assert.Equal(a.Root.Id, b.Root.Id);
            var index = new IndexStore(Path.Combine(Root, "idx-" + b.Generation.IndexSpace.ToHexLower()));
            segment = index.PathOf(index.OpenCatalog(b.Generation.Catalog).Entries[0].Segment.Id);
        }
        File.Delete(segment);
        await Assert.ThrowsAnyAsync<IOException>(() => store.SweepAsync(ticket));
    }

    [Fact]
    public async Task DuplicateHeadsNeverHideAChangedSecondaryRefOrBudgetViolation()
    {
        string[] names = ["main", .. Enumerable.Range(1, 255).Select(i => $"ref-{i}")];
        PublicationFiles.CreateCollectible(Root, TimeSpan.Zero, names, 3);
        var store = Store();
        var first = await SeedAsync(store);
        var second = (await store.RebuildAsync("main", first)).Head;
        var third = (await store.RebuildAsync("main", second)).Head;
        foreach (var name in names.Skip(1)) Alias(name, third);
        var limited = new RepositoryStore(Root, new() { MaxHistory = 2 });
        await Assert.ThrowsAsync<InvalidDataException>(() => limited.SweepAsync(limited.Retire(second)));
        var ticket = store.Retire(second);
        Assert.Equal(0, await store.SweepAsync(ticket));
        Assert.Equal(3, _visits);
        await store.RebuildAsync("ref-255", third);
        await Assert.ThrowsAsync<PublicationConflictException>(() => store.SweepAsync(ticket));
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task CancellationOrSecondaryDriftAfterSharedScrubPreventsUnlink(bool cancel)
    {
        PublicationFiles.CreateCollectible(Root, TimeSpan.Zero, ["main", "backup"]);
        var publisher = Store();
        var first = await SeedAsync(publisher);
        var second = (await publisher.RepackAsync(first, collapseAlternates: true)).Head;
        Alias("backup", second);
        using var cts = new CancellationTokenSource();
        var collector = new RepositoryStore(Root, checkpoint: point =>
        {
            if (point != PublicationPoint.HistoryVerified) return;
            if (cancel) cts.Cancel();
            else Alias("backup", first); // Inject a different valid pin before the exclusive recheck.
        });
        var ticket = collector.Retire(first);
        if (cancel)
            await Assert.ThrowsAnyAsync<OperationCanceledException>(() => collector.SweepAsync(ticket, cts.Token));
        else
            await Assert.ThrowsAsync<PublicationConflictException>(() => collector.SweepAsync(ticket));
        using var prior = publisher.Open(first);
        await prior.VerifyAsync();
    }

    [Fact]
    public async Task MigrationVerifiesSharedHistoryOnceAndChecksEverySequence()
    {
        Directory.CreateDirectory(Root);
        var store = Store();
        var first = await SeedAsync(store);
        var second = (await store.RebuildAsync("main", first)).Head;
        Alias("also", second);
        Alias("pin", first);
        var heads = new Dictionary<string, RepositoryHead> { ["main"] = second, ["also"] = second, ["pin"] = first };
        string copy = Path.Combine(_parent, "copy");
        await store.MigrateAsync(copy, heads, TimeSpan.Zero);
        Assert.Equal(2, _visits);
        var managed = new RepositoryStore(copy);
        foreach (var (name, head) in heads) Assert.Equal(head, managed.Head(name));

        Alias("also", heads["also"] = new(second.Id, 1));
        string rejected = Path.Combine(_parent, "invalid");
        await Assert.ThrowsAsync<InvalidDataException>(() => store.MigrateAsync(rejected, heads, TimeSpan.Zero));
        Assert.False(Directory.Exists(rejected));
    }
}
