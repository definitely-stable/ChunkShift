using ChunkShift.Primitives;
using ChunkShift.Repository.Indexes;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Indexes;

public sealed partial class IndexRecoveryTests
{
    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task LayerRunsMatchIndependentSingleLayerLookupsAcrossGapsAndCopies(bool reuse)
    {
        var store = Store(new() { MaxSegmentLocations = 64 });
        var data = Enumerable.Range(0, 960).Select(BitConverter.GetBytes).ToArray();
        var ordered = data.OrderBy(x => Key(x), Comparer<ChunkObjectKey>.Create(IndexOrder.Compare)).ToArray();
        var delta = await WriteAsync(1, Sha, [ordered[0], ordered[499], ordered[^1]]);
        var sparse = await WriteAsync(2, Sha, ordered.Where((_, i) => i % 53 == 0));
        var stable = await WriteAsync(3, Sha, ordered.Where((_, i) => i % 5 != 0));
        var alternate = await WriteAsync(4, Sha, ordered.Where((_, i) => i % 11 == 0));
        var secondSuite = await WriteAsync(5, Blake, data.Take(125));
        var extra = await WriteAsync(6, Blake, data.Take(9));
        var levels = new[]
        {
            (0, (await IndexRebuilder.RebuildAsync(store, [delta])).Catalog),
            (0, (await IndexRebuilder.RebuildAsync(store, [sparse])).Catalog),
            (1, (await IndexRebuilder.RebuildAsync(store, [stable, alternate, secondSuite, extra])).Catalog),
            // Include the same physical pack in a different segment after a rebase.
            (2, (await IndexRebuilder.RebuildAsync(store, [delta, alternate])).Catalog)
        };
        var slots = levels.SelectMany(pair => pair.Item2.Entries.ToArray()
            .Select(s => s with { Level = pair.Item1 })).ToArray();
        var catalog = IndexCatalog.Create(slots, null, store.Limits);
        var view = new GlobalIndex(store, catalog, reuse);
        var oracle = levels.Select(pair => Read(store, pair.Item2)).ToArray();
        var all = ordered.Select(x => Key(x)).Concat(data.Select(x => Key(x, Blake)))
            .Order(Comparer<ChunkObjectKey>.Create(IndexOrder.Compare)).ToArray();
        foreach (int stride in new[] { 1, 30, 23, 3, 1000, 1 })
        {
            var queries = all.Where((_, i) => i % stride == 0).ToArray();
            var expected = queries.SelectMany((key, i) => oracle.SelectMany(reader => reader.Locate(key))
                .Distinct().Select(hit => (i, hit))).ToArray();
            var actual = new List<(int, IndexHit)>();
            view.BatchLocate(queries, (i, hit) => actual.Add((i, hit)));
            Assert.Equal(expected, actual);
            Assert.InRange(view.ResidentImageBytes, 1, view.MaximumResidentBytes);
        }

        using var cts = new CancellationTokenSource();
        Assert.Throws<OperationCanceledException>(() =>
            view.BatchLocate(all, (_, _) => cts.Cancel(), cts.Token));
        Assert.Throws<ArgumentException>(() => view.BatchLocate([all[1], all[0]], (_, _) => Assert.Fail()));
        Assert.Throws<InvalidOperationException>(() =>
            view.BatchLocate(all, (_, hit) => view.Locate(hit.Frame.Key)));
        var again = new List<IndexHit>();
        view.BatchLocate(all, (_, hit) => again.Add(hit));
        var walk = new List<IndexHit>();
        view.VisitAll(walk.Add);
        Assert.Equal(walk, again);
    }

    [Fact]
    public async Task SkippingSparseQueriesDoesNotBypassTheLastTieOrItsBudget()
    {
        var store = Store(new() { MaxCopiesPerKey = 1 });
        var data = Enumerable.Range(0, 256).Select(BitConverter.GetBytes)
            .OrderBy(x => Key(x), Comparer<ChunkObjectKey>.Create(IndexOrder.Compare)).ToArray();
        var a = (await IndexRebuilder.RebuildAsync(store,
            [await WriteAsync(1, Sha, [data[0], data[^1]])])).Catalog;
        var b = (await IndexRebuilder.RebuildAsync(store,
            [await WriteAsync(2, Sha, data.Skip(1))])).Catalog;
        var slots = new SegmentSlot[] { new(0, a.Entries[0].Segment), b.Entries[0] };
        var view = new GlobalIndex(store, IndexCatalog.Create(slots, null, store.Limits));
        var keys = data.Select(x => Key(x)).ToArray();
        int received = 0;
        Assert.Throws<IndexLimitException>(() => view.BatchLocate(keys, (_, _) => ++received));
        Assert.Equal(keys.Length - 1, received);
        Assert.Single(view.Locate(keys[0]));
    }

    [Fact]
    public async Task RebasedCopiesAcrossTheSmallGroupThresholdRemainExact()
    {
        var store = Store();
        var sources = new List<IndexSource>();
        for (int i = 0; i < 10; ++i)
            sources.Add(await WriteAsync(i + 1, Sha, [[1], [2]]));
        var left = (await IndexRebuilder.RebuildAsync(store, sources.Take(6).ToArray())).Catalog;
        var right = (await IndexRebuilder.RebuildAsync(store, sources.Skip(1).Reverse().ToArray())).Catalog;
        var slots = new SegmentSlot[] { new(0, left.Entries[0].Segment), right.Entries[0] };
        var catalog = IndexCatalog.Create(slots, null, store.Limits);
        var view = new GlobalIndex(store, catalog);
        foreach (var key in new[] { Key([1]), Key([2]), Key([1]) })
        {
            var expected = Read(store, left).Locate(key).Concat(Read(store, right).Locate(key)).Distinct().ToArray();
            Assert.Equal(10, expected.Length);
            Assert.Equal(expected, view.Locate(key));
        }
        var narrow = new GlobalIndex(Store(new() { MaxCopiesPerKey = 9 }), catalog);
        Assert.Throws<IndexLimitException>(() => narrow.Locate(Key([1])));
    }
}
