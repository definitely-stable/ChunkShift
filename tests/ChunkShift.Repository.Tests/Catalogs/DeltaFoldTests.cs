using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Catalogs;

public sealed partial class PublicationTests
{
    private IndexStore FoldIndex(RepositoryReadView view, RepositoryLimits? limits = null) =>
        new PublicationFiles(_dir, limits ?? Policy, null).Index(view.Generation.IndexSpace);

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task FoldPreservesTheStablePartOfASplitPackAndItsOldReader(bool warm)
    {
        var limits = Policy with { Index = Policy.Index with { MaxSegmentLocations = 2 } };
        var store = Store(limits: limits);
        var seed = await store.PublishAsync(Main, null, [await PackAsync(Sha, [0])]);
        // Two full slots rotate into L1. Only the fifth key stays in L0.
        var split = await PackAsync(Sha, [1], [2], [3], [4], [5]);
        var added = await store.PublishAsync(Main, seed.Head, [split]);
        var prior = await store.PublishAsync(Main, added.Head, [await PackAsync(Sha, [0])]);
        var pinned = store.Open(Main);
        var index = FoldIndex(pinned, limits);
        var before = index.OpenCatalog(pinned.Generation.Catalog).Entries.ToArray();
        Assert.Equal(0, before[1].Level);
        Assert.Equal(1, before[1].Segment.Keys);
        Assert.Equal(split, index.OpenSegment(before[1].Segment).PackAt(0));
        if (!warm) store = Store(limits: limits);

        var result = await store.PublishAsync(Main, prior.Head, [await PackAsync(Sha, [6])]);
        var current = store.Open(Main);
        var after = index.OpenCatalog(current.Generation.Catalog).Entries.ToArray();
        Assert.Equal(warm ? pinned.Root.Locations : 0, result.InheritedLocations);
        Assert.Equal(before[2..], after[2..]);
        Assert.Equal(0, after[1].Level);
        Assert.Equal(2, after[1].Segment.Keys);
        Assert.Empty(pinned.Locate(Key([6])));
        Assert.Single(current.Locate(Key([6])));
        Assert.Equal(2, current.Locate(Key([0])).Length);
        await pinned.VerifyAsync();
        await current.VerifyAsync();
    }

    [Theory]
    [InlineData("retired")]
    [InlineData("replacement")]
    [InlineData("stable")]
    public async Task FoldRechecksInputsAndOutputAfterRefStaging(string fault)
    {
        Action? inject = null;
        var store = Store(point =>
        {
            if (point == PublicationPoint.RefStaged) inject?.Invoke();
        });
        var prior = await FillDeltasAsync(store);
        var view = store.Open(Main);
        var index = FoldIndex(view);
        var before = index.OpenCatalog(view.Generation.Catalog).Entries.ToArray();
        string? path = null;
        inject = () =>
        {
            // Only the replacement holds two copies of the shared key.
            path = fault == "replacement"
                ? Assert.Single(Directory.EnumerateFiles(index.DirectoryPath, "*.gix"),
                    p => new FileInfo(p).Length == IndexWire.SegmentBytes(1, 1, 2))
                : index.PathOf(before[fault == "retired" ? 0 : 2].Segment.Id);
            Corrupt(path);
        };
        var extra = await PackAsync(Sha, [1]);
        await Assert.ThrowsAsync<InvalidDataException>(() => store.PublishAsync(Main, prior.Head, [extra]));
        Assert.Equal(prior.Head, store.Head(Main));
        Assert.NotNull(path);
        Corrupt(path); // Restore the original footer.
        await view.VerifyAsync();
    }

    private async Task<PublicationResult> FillDeltasAsync(RepositoryStore store, bool mixed = false)
    {
        var seed = await store.PublishAsync(Main, null, [await PackAsync(Sha, [0])]);
        var first = await store.PublishAsync(Main, seed.Head, [await PackAsync(mixed ? Blake : Sha, [0])]);
        return await store.PublishAsync(Main, first.Head, [await PackAsync(Sha, [0])]);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task FullCompactionMakesProgressWhenFoldingCannotFreeASlotOrEnoughBytes(bool mixed)
    {
        // Two suites need two L0 slots. For a single suite the fold fits
        // one slot, but its image plus the next delta exceeds this view.
        var limits = mixed ? Policy : Policy with
        {
            Index = Policy.Index with { MaxViewBytes = 3 * IndexWire.SegmentBytes(1, 0, 1) }
        };
        var store = Store(limits: limits);
        var prior = await FillDeltasAsync(store, mixed);
        var result = await store.PublishAsync(Main, prior.Head, [await PackAsync(Sha, [1])]);
        Assert.Equal(0, result.InheritedLocations);
        var view = store.Open(Main);
        var slots = FoldIndex(view, limits).OpenCatalog(view.Generation.Catalog).Entries.ToArray();
        Assert.Single(slots, slot => slot.Level == 0);
        await view.VerifyAsync();
    }

    [Fact]
    public async Task RepeatedFoldsAndExplicitCompactionRetainEveryCopy()
    {
        var store = Store();
        var prior = await FillDeltasAsync(store);
        var original = store.Open(Main);
        var index = FoldIndex(original);
        var stable = index.OpenCatalog(original.Generation.Catalog).Entries[^1];
        for (int copies = 4; copies <= 6; ++copies)
        {
            prior = await store.PublishAsync(Main, prior.Head, [await PackAsync(Sha, [0])]);
            Assert.Equal(copies - 1, prior.InheritedLocations);
            var view = store.Open(Main);
            Assert.Equal(stable, index.OpenCatalog(view.Generation.Catalog).Entries[^1]);
            Assert.Equal(copies, view.Locate(Key([0])).Length);
        }
        var compact = await store.CompactAsync(Main, prior.Head);
        var final = store.Open(compact.Head);
        Assert.Equal(1, Assert.Single(index.OpenCatalog(final.Generation.Catalog).Entries.ToArray()).Level);
        Assert.Equal(6, final.Locate(Key([0])).Length);
        await final.VerifyAsync();
    }

    [Theory]
    [InlineData(4096, 4096, true)]
    [InlineData(4097, 1, false)]
    [InlineData(2, 4097, false)]
    public async Task FoldBoundsOldAndNewPhysicalLocationsSeparately(int old, int incoming, bool fold)
    {
        static byte[][] Payloads(int n) => Enumerable.Range(0, n).Select(BitConverter.GetBytes).ToArray();
        var limits = Policy with { Index = Policy.Index with { SortRows = 8192 } };
        var store = Store(limits: limits);
        var seed = await store.PublishAsync(Main, null, [await PackAsync(Sha, Payloads(1))]);
        // The two old deltas repeat key zero, so 4,097 rows still have only 4,096 distinct keys.
        var first = await store.PublishAsync(Main, seed.Head, [await PackAsync(Sha, Payloads(1))]);
        var prior = await store.PublishAsync(Main, first.Head, [await PackAsync(Sha, Payloads(old - 1))]);
        var result = await store.PublishAsync(Main, prior.Head, [await PackAsync(Sha, Payloads(incoming))]);
        var view = store.Open(Main);
        var slots = FoldIndex(view, limits).OpenCatalog(view.Generation.Catalog).Entries.ToArray();
        Assert.Equal(fold ? 2 : 1, slots.Count(slot => slot.Level == 0));
        Assert.Equal(fold ? old + 1 : 0, result.InheritedLocations);
        await view.VerifyAsync();
    }

    [Fact]
    public async Task FoldRejectsResealedReplacementWithOnlyTheFrameCrcChanged()
    {
        var store = Store();
        var prior = await FillDeltasAsync(store);
        var view = store.Open(prior.Head);
        var index = FoldIndex(view);
        var before = index.OpenCatalog(view.Generation.Catalog);
        var images = before.Entries[..2].ToArray().Select(s => index.OpenSegment(s.Segment)).ToArray();
        var packs = images.ToDictionary(s => s.PackAt(0).PackId, s => s.PackAt(0));
        var rows = images.Select(s => s.Location(0)).ToArray();
        Array.Sort(rows, IndexOrder.Compare);
        var first = rows[0].Frame;
        rows[0] = rows[0] with { Frame = first with { Crc32C = first.Crc32C ^ 1 } };
        var changed = IndexSegment.Create(rows, packs, Policy.Index);
        index.Put(changed);
        var folded = IndexCatalog.Create([new(0, changed.Descriptor), before.Entries[^1]], before.Id, Policy.Index);
        index.Put(folded);
        var incoming = await PackAsync(Sha, [2]);
        var delta = await IndexRebuilder.RebuildAsync(index, [new(PathOf(incoming), incoming)]);
        var candidate = IndexRebuilder.Overlay(folded, delta.Catalog, Policy.Index, default);
        Assert.Equal(4, index.Validate(candidate).Locations);
        var proof = new RepositoryReadView.DeltaFold(before, folded);
        Assert.Throws<InvalidDataException>(() => proof.Verify(index, candidate, default));
    }

    [Fact]
    public async Task OnlyTheExactAdmittedCatalogAndPolicyCanReuseParsing()
    {
        var metrics = new IndexReadMetrics();
        var limits = Policy with { Index = Policy.Index with { ReadMetrics = metrics } };
        var store = Store(limits: limits);
        var seed = await store.PublishAsync(Main, null, [await PackAsync(Sha, [1], [2])]);
        var view = store.Open(seed.Head);
        var index = FoldIndex(view, limits);
        var prior = index.OpenCatalog(view.Generation.Catalog);
        var d = prior.Entries[0].Segment;
        var receipt = RepositoryStore.AdmittedParent.Bind(store, view.Generation, view.Root, prior);
        Assert.NotNull(receipt);
        Assert.Null(RepositoryStore.AdmittedParent.Bind(Store(limits: limits), view.Generation, view.Root, prior));
        var proof = new GlobalIndex.VerifiedSuffix(receipt, prior, 1);
        Assert.Equal(d, proof.At(1, limits.Index));
        Assert.Null(proof.At(1, limits.Index with { }));
        Assert.Null(proof.At(2, limits.Index));
        var other = IndexCatalog.Create([new(2, d)], null, limits.Index);
        Assert.Throws<InvalidDataException>(() => new GlobalIndex.VerifiedSuffix(receipt, other, 1));

        var next = await PackAsync(Sha, [1]);
        metrics.ImageBytes = metrics.ParsedBytes = 0;
        var result = await store.PublishAsync(Main, seed.Head, [next]);
        Assert.Equal(d.Bytes, metrics.ImageBytes - metrics.ParsedBytes);
        Assert.True(metrics.ParsedBytes > 0);
        metrics.ImageBytes = metrics.ParsedBytes = 0;
        await store.Open(result.Head).VerifyAsync();
        Assert.True(metrics.ImageBytes >= d.Bytes);
        Assert.Equal(metrics.ImageBytes, metrics.ParsedBytes);
        Assert.Null(RepositoryStore.AdmittedParent.Bind(store, view.Generation, view.Root, prior));
    }

    [Theory]
    [InlineData(11)]
    [InlineData(47)]
    [InlineData(149)]
    public async Task RangeTraversalAndExactLookupAgreeAtEveryLayerBoundary(int seed)
    {
        var limits = Policy with { Index = Policy.Index with { MaxSegmentLocations = 7, MaxDeltas = 8 } };
        var index = new IndexStore(_dir, limits.Index);
        var random = new Random(seed);
        var slots = new List<SegmentSlot>();
        var keys = new HashSet<ChunkObjectKey>();
        for (int level = 0; level <= 4; ++level)
        {
            var packs = new List<IndexSource>();
            foreach (var suite in new[] { Blake, Sha })
            {
                for (int i = 0; i < (level == 0 ? 1 : 2); ++i)
                {
                    var values = Enumerable.Range(0, 64).OrderBy(_ => random.Next()).Take(level == 0 ? 5 : 17)
                        .Select(BitConverter.GetBytes).ToArray();
                    var pack = await PackAsync(suite, values);
                    foreach (var value in values) keys.Add(Key(value, suite));
                    packs.Add(new(PathOf(pack), pack));
                }
            }
            var part = await IndexRebuilder.RebuildAsync(index, packs);
            foreach (var slot in part.Catalog.Entries.ToArray()) slots.Add(new(level, slot.Segment));
        }
        var catalog = IndexCatalog.Create(slots.ToArray(), null, limits.Index);
        var cursor = new GlobalIndex(index, catalog);
        var queries = keys.ToArray();
        Array.Sort(queries, IndexOrder.Compare);
        var expected = new List<IndexHit>();
        cursor.BatchLocate(queries, (_, hit) => expected.Add(hit));
        var actual = new List<IndexHit>();
        cursor.VisitAll(actual.Add);
        Assert.Equal(expected, actual);
        using var cancel = new CancellationTokenSource();
        Assert.Throws<OperationCanceledException>(() => cursor.VisitAll(_ => cancel.Cancel(), cancel.Token));
        actual.Clear();
        cursor.VisitAll(actual.Add);
        Assert.Equal(expected, actual);
    }

    [Fact]
    public async Task RebaseDropsTheFoldAndItsProofWhenARebuildWins()
    {
        using var gate = new PauseOnce(PublicationPoint.RefStaged);
        bool armed = false;
        var writer = Store(point => { if (armed) gate.Checkpoint(point); });
        var prior = await FillDeltasAsync(writer);
        var pinned = writer.Open(Main);
        var extra = await PackAsync(Sha, [0]);
        armed = true;
        var pending = Task.Run(() => writer.PublishAsync(Main, prior.Head, [extra], maxAttempts: 2));
        RepositoryReadView rebuilt;
        try
        {
            await gate.WaitAsync();
            var other = Store();
            rebuilt = other.Open((await other.RebuildAsync(Main, prior.Head)).Head);
        }
        finally { gate.Resume(); }
        var result = await pending;
        var current = writer.Open(Main);
        Assert.Equal(1, result.Rebases);
        Assert.Equal(0, result.InheritedLocations);
        Assert.NotEqual(pinned.Generation.IndexSpace, rebuilt.Generation.IndexSpace);
        Assert.Equal(rebuilt.Generation.IndexSpace, current.Generation.IndexSpace);
        Assert.Equal(rebuilt.Generation.Head.Id, current.Generation.Parent);
        Assert.Equal(3, pinned.Locate(Key([0])).Length);
        Assert.Equal(4, current.Locate(Key([0])).Length);
        await pinned.VerifyAsync();
        await current.VerifyAsync();
    }
}
