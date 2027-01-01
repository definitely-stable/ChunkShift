using ChunkShift.Primitives;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Indexes;

public sealed partial class IndexRecoveryTests
{
    [Fact]
    public async Task CompactionReusesUnrelatedRangesAndDoesNotNeedPayloadFiles()
    {
        // Three disjoint keys. Both outside ranges are L0 deltas. A single
        // new segment spanning them would swallow the untouched middle range.
        var data = Enumerable.Range(1, 3).Select(BitConverter.GetBytes)
            .OrderBy(x => Key(x), Comparer<ChunkObjectKey>.Create(IndexOrder.Compare)).ToArray();
        var a = await WriteAsync(1, Sha, [data[0]]);
        var b = await WriteAsync(2, Sha, [data[1]]);
        var c = await WriteAsync(3, Sha, [data[2]]);
        var store = Store();
        var middle = (await IndexRebuilder.RebuildAsync(store, [b])).Catalog;
        Assert.True(store.TryAdvance(middle.Id));
        var old = Read(store, middle);
        var left = (await IndexRebuilder.RebuildAsync(store, [a])).Catalog;
        var right = (await IndexRebuilder.RebuildAsync(store, [c])).Catalog;
        var plus = IndexRebuilder.AddDelta(store, middle.Id, left.Id);
        Assert.True(store.TryAdvance(plus.Id));
        var both = IndexRebuilder.AddDelta(store, plus.Id, right.Id);
        Assert.True(store.TryAdvance(both.Id));
        Assert.Equal(both.Id, IndexRebuilder.AddDelta(store, both.Id, right.Id).Id);
        Assert.Throws<IndexLimitException>(() => Store(new() { MaxDeltas = 1 }).OpenCatalog(both.Id));

        foreach (var source in new[] { a, b, c }) File.Delete(source.Path);
        var compaction = IndexRebuilder.Compact(store, both.Id);
        Assert.Equal(2, compaction.Inputs);
        Assert.Equal(2, compaction.Outputs);
        Assert.Equal(0, compaction.BytesWritten); // both identical objects already exist
        Assert.Equal(2 * (96 + 62 + 76), compaction.BytesRead);
        var next = compaction.Catalog;
        Assert.Equal(3, next.Entries.Length);
        Assert.Equal(middle.Entries[0], next.Entries[1]);
        Assert.All(next.Entries.ToArray(), e => Assert.Equal(1, e.Level));
        Assert.Equal(both.Id, store.HeadId());
        Assert.True(store.TryAdvance(next.Id));
        Assert.False(store.TryAdvance(both.Id));
        Assert.Empty(old.Locate(Key(data[0])));
        Assert.Single(old.Locate(Key(data[1])));
        var compacted = Read(store, next);
        foreach (var raw in data) Assert.Single(compacted.Locate(Key(raw)));
        Assert.Equal(next.Id, IndexRebuilder.Compact(store, next.Id).Catalog.Id);
    }

    [Fact]
    public async Task CompactionMayRecreateAnIdenticalDeeperPartition()
    {
        var store = Store();
        var a = await WriteAsync(1, Sha, [[1]]);
        var b = await WriteAsync(2, Sha, [[2]]);
        var left = (await IndexRebuilder.RebuildAsync(store, [a])).Catalog;
        var right = (await IndexRebuilder.RebuildAsync(store, [b])).Catalog;
        var both = (await IndexRebuilder.RebuildAsync(store, [a, b])).Catalog;
        var deep = new SegmentSlot(2, both.Entries[0].Segment);
        var current = IndexCatalog.Create(
            [new(0, left.Entries[0].Segment), new(0, right.Entries[0].Segment), deep], null, store.Limits);
        store.Put(current);
        Assert.True(store.TryAdvance(current.Id));
        var compacted = IndexRebuilder.Compact(store, current.Id);
        Assert.Equal(0, compacted.BytesWritten);
        Assert.Equal(deep, Assert.Single(compacted.Catalog.Entries.ToArray()));
        Assert.True(store.TryAdvance(compacted.Catalog.Id));
        Assert.Single(Read(store, compacted.Catalog).Locate(Key([1])));
        Assert.Single(Read(store, compacted.Catalog).Locate(Key([2])));
    }

    [Fact]
    public async Task DifferentRepresentationsAndRepeatedPhysicalRowsSurviveRebaseAndCompaction()
    {
        var store = Store();
        byte[] raw = new byte[4096];
        var first = await WriteAsync(5, Sha, [raw, [3]]);
        var second = await WriteAsync(2, Sha, [[2], raw], true);
        var baseCatalog = (await IndexRebuilder.RebuildAsync(store, [first])).Catalog;
        Assert.True(store.TryAdvance(baseCatalog.Id));
        var both = (await IndexRebuilder.RebuildAsync(store, [first, second])).Catalog;
        var delta = IndexRebuilder.AddDelta(store, baseCatalog.Id, both.Id);
        Assert.Equal(6, delta.Locations);
        Assert.True(store.TryAdvance(delta.Id));
        var before = Read(store, delta);
        var hits = before.Locate(Key(raw));
        Assert.Equal(2, hits.Length);
        Assert.Equal(2, hits.Select(h => h.Frame.Encoding).Distinct().Count());
        var result = IndexRebuilder.Compact(store, delta.Id);
        Assert.Equal(2, result.Inputs);
        Assert.Equal(1, result.Outputs);
        Assert.Equal(4, result.Catalog.Locations);
        Assert.Equal(both.Entries[0].Segment.Id, result.Catalog.Entries[0].Segment.Id);
        Assert.True(store.TryAdvance(result.Catalog.Id));
        Assert.Equal(hits, Read(store, result.Catalog).Locate(Key(raw)));
        var retired = await IndexRebuilder.RebuildAsync(store, [second], result.Catalog.Id);
        Assert.True(store.TryAdvance(retired.Catalog.Id));
        Assert.Single(Read(store, retired.Catalog).Locate(Key(raw)));
        Assert.Equal(2, before.Locate(Key(raw)).Length);
        Assert.Equal(2, Read(store, result.Catalog).Locate(Key(raw)).Length);
    }

    [Fact]
    public async Task BusyLocalGuardDoesNotPublishAndAllowsRetry()
    {
        var store = Store();
        var catalog = (await IndexRebuilder.RebuildAsync(store, [])).Catalog;
        using (File.Open(Path.Combine(store.DirectoryPath, "index.lock"),
            FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None))
        {
            Assert.False(store.TryAdvance(catalog.Id));
            Assert.Null(store.HeadId());
        }
        Assert.True(store.TryAdvance(catalog.Id));
        Assert.Equal(catalog.Id, store.HeadId());
    }

    [Fact]
    public async Task TwoLocalWritersHaveOneWinnerAndALoserCanRebase()
    {
        var store = Store();
        var other = Store();
        var start = (await IndexRebuilder.RebuildAsync(store, [])).Catalog;
        Assert.Empty(Read(store, start).Locate(Key([7])));
        Assert.True(store.TryAdvance(start.Id));
        var one = (await IndexRebuilder.RebuildAsync(store, [await WriteAsync(1, Blake, [[2]])])).Catalog;
        var two = (await IndexRebuilder.RebuildAsync(other, [await WriteAsync(2, Sha, [[2]])])).Catalog;
        var a = IndexRebuilder.AddDelta(store, start.Id, one.Id);
        var b = IndexRebuilder.AddDelta(other, start.Id, two.Id);
        Assert.Equal(start.Id, store.HeadId());
        var decisions = await Task.WhenAll(Task.Run(() => store.TryAdvance(a.Id)), Task.Run(() => other.TryAdvance(b.Id)));
        Assert.NotEqual(decisions[0], decisions[1]);
        var winner = decisions[0] ? a : b;
        var loser = decisions[0] ? two : one;
        Assert.Equal(winner.Id, other.HeadId());
        var next = IndexRebuilder.AddDelta(store, winner.Id, loser.Id);
        Assert.True(store.TryAdvance(next.Id));
        var both = Read(other, next);
        Assert.Single(both.Locate(Key([2], Sha)));
        Assert.Single(both.Locate(Key([2], Blake)));
        Assert.Equal(1, Read(store, winner).Catalog.Locations);
        Assert.False(other.TryAdvance(a.Id));
        Assert.False(other.TryAdvance(b.Id));
        Assert.Equal(next.Id, other.HeadId());
        Assert.Empty(Directory.GetFiles(store.DirectoryPath, "*.tmp"));
    }

    [Fact]
    public async Task AbsentCorruptOrUnsealedInputsCannotReplaceHead()
    {
        var store = Store();
        var a = await WriteAsync(1, Sha, [[1]]);
        var b = await WriteAsync(2, Sha, [[2]]);
        var original = (await IndexRebuilder.RebuildAsync(store, [a])).Catalog;
        Assert.True(store.TryAdvance(original.Id));
        var candidate = (await IndexRebuilder.RebuildAsync(store, [b], original.Id)).Catalog;
        var id = candidate.Entries[0].Segment.Id;
        string segmentPath = store.PathOf(id);
        var good = File.ReadAllBytes(segmentPath);
        File.Delete(segmentPath);
        Assert.Throws<FileNotFoundException>(() => store.TryAdvance(candidate.Id));
        Assert.Equal(original.Id, store.HeadId());
        var damaged = good.ToArray();
        damaged[64] ^= 1;
        File.WriteAllBytes(segmentPath, damaged);
        Assert.Throws<InvalidDataException>(() => store.TryAdvance(candidate.Id));
        await Assert.ThrowsAsync<InvalidDataException>(() => IndexRebuilder.RebuildAsync(store, [b], original.Id));
        Assert.Equal(damaged, File.ReadAllBytes(segmentPath));
        Assert.Equal(original.Id, store.HeadId());
        File.WriteAllBytes(segmentPath, good);
        using var cts = new CancellationTokenSource();
        cts.Cancel();
        Assert.Throws<OperationCanceledException>(() => store.TryAdvance(candidate.Id, cts.Token));
        await Assert.ThrowsAsync<OperationCanceledException>(() =>
            IndexRebuilder.RebuildAsync(store, [b], original.Id, cts.Token));
        File.WriteAllBytes(store.PathOf(candidate.Id), []);
        Assert.Throws<InvalidDataException>(() => store.TryAdvance(candidate.Id));
        Assert.Equal(original.Id, store.HeadId());
        Assert.Single(Read(store, original).Locate(Key([1])));
        File.WriteAllBytes(Path.Combine(store.DirectoryPath, "index.head"), new byte[72]);
        Assert.Throws<InvalidDataException>(() => store.HeadId());
    }

    [Fact]
    public async Task InvalidCatalogProjectionMissingFramesAndConflictingPackIdsFailAdmission()
    {
        var store = Store(new() { MaxSegmentLocations = 1 });
        var input = await WriteAsync(3, Sha, [[1], [2]]);
        var first = (await IndexRebuilder.RebuildAsync(store, [input])).Catalog;
        var bad = first.Entries[0].Segment with { First = default, Last = default };
        var wrong = IndexCatalog.Create([new(1, bad)], null, store.Limits);
        store.Put(wrong);
        Assert.Throws<InvalidDataException>(() => store.TryAdvance(wrong.Id));
        var missing = IndexCatalog.Create([first.Entries[0]], null, store.Limits);
        store.Put(missing);
        Assert.Throws<InvalidDataException>(() => store.TryAdvance(missing.Id));
        Assert.Null(store.HeadId());
        Assert.True(store.TryAdvance(first.Id));
        var replaced = await WriteAsync(3, Sha, [[3], [4]]);
        var alt = (await IndexRebuilder.RebuildAsync(store, [replaced])).Catalog;
        var colliding = IndexRebuilder.AddDelta(store, first.Id, alt.Id);
        Assert.Throws<InvalidDataException>(() => store.TryAdvance(colliding.Id));
        Assert.Equal(first.Id, store.HeadId());
    }

    [Fact]
    public async Task LayeredCopiesMustStayRebuildableWithinTheSameLimits()
    {
        var a = await WriteAsync(1, Sha, [[1]]);
        var b = await WriteAsync(2, Sha, [[1]]);
        var store = Store();
        var basis = (await IndexRebuilder.RebuildAsync(store, [a])).Catalog;
        var extra = (await IndexRebuilder.RebuildAsync(store, [b])).Catalog;
        var next = IndexRebuilder.AddDelta(store, basis.Id, extra.Id);
        Assert.True(store.TryAdvance(basis.Id));
        foreach (var limits in new IndexLimits[]
        {
            new() { MaxSegmentPacks = 1 }, new() { MaxSegmentLocations = 1 }, new() { MaxSegmentBytes = 343 }
        })
        {
            Assert.Throws<IndexLimitException>(() => Store(limits).TryAdvance(next.Id));
            Assert.Equal(basis.Id, store.HeadId());
        }
        Assert.True(Store(new() { MaxSegmentBytes = 344 }).TryAdvance(next.Id));
    }

    [Fact]
    public async Task ViewBudgetDrivesOutputCutsBeforeAnyGenerationIsSelected()
    {
        var source = await WriteAsync(1, Sha, [[1], [2]]);
        var store = Store(new() { MaxViewBytes = 234 });
        var result = await IndexRebuilder.RebuildAsync(store, [source]);
        Assert.Equal(2, result.Catalog.Entries.Length);
        Assert.Equal(234, Read(store, result.Catalog).MaximumResidentBytes);
        Assert.True(store.TryAdvance(result.Catalog.Id));
        var narrow = Store(new() { MaxViewBytes = 233 });
        await Assert.ThrowsAsync<IndexLimitException>(() => IndexRebuilder.RebuildAsync(narrow, [source]));
        Assert.Equal(result.Catalog.Id, store.HeadId());
    }

    [Theory]
    [InlineData(467, 4, 0)]
    [InlineData(468, 2, 2)]
    public async Task RetainedImagesObeyTheExactViewBudget(long budget, int expectedOpens, int hits)
    {
        var store = Store(new() { MaxSegmentLocations = 1, MaxViewBytes = budget });
        var source = await WriteAsync(1, Sha, [[1], [2], [3]]);
        var generation = (await IndexRebuilder.RebuildAsync(store, [source])).Catalog;
        var view = new GlobalIndex(store, generation, reuseImages: true);
        var keys = generation.Entries.ToArray()
            .Select(s => new ChunkObjectKey(Sha, new(s.Segment.First))).ToArray();
        for (int pass = 0; pass < 2; ++pass)
        {
            var answers = new List<IndexHit>();
            view.BatchLocate(keys.AsSpan(0, 2), (_, hit) => answers.Add(hit));
            Assert.Equal(keys[..2], answers.Select(a => a.Frame.Key));
            Assert.True(view.ResidentImageBytes <= budget);
        }
        Assert.Equal(expectedOpens, view.SegmentsOpened);
        Assert.Equal(hits, view.SpareHits);
        Assert.Single(view.Locate(keys[2]));
        Assert.Single(view.Locate(keys[0]));
        Assert.Equal(expectedOpens + 2, view.SegmentsOpened);
        Assert.True(view.ResidentImageBytes <= budget);
    }

    [Theory]
    [InlineData(529, 4, 0)]
    [InlineData(530, 2, 2)]
    public async Task LastShortSlotCanRetainTheLargerPredecessorWhenTheGenerationFits(int budget, int opens, int hits)
    {
        var store = Store(new() { MaxSegmentLocations = 2, MaxViewBytes = budget });
        var pack = await WriteAsync(1, Sha, [[1], [2], [3]]);
        var catalog = (await IndexRebuilder.RebuildAsync(store, [pack])).Catalog;
        Assert.Equal([296L, 234L], catalog.Entries.ToArray().Select(e => e.Segment.Bytes));
        var view = new GlobalIndex(store, catalog, reuseImages: true);
        var keys = catalog.Entries.ToArray().Select(e => new ChunkObjectKey(Sha, new(e.Segment.First))).ToArray();
        for (int pass = 0; pass < 2; ++pass)
        {
            int emitted = 0;
            view.BatchLocate(keys, (i, hit) =>
            {
                Assert.Equal(keys[emitted++], hit.Frame.Key);
                Assert.True(view.ResidentImageBytes <= budget);
            });
            Assert.Equal(2, emitted);
        }
        Assert.Equal(opens, view.SegmentsOpened);
        Assert.Equal(hits, view.SpareHits);
    }

    [Fact]
    public async Task AnOverBudgetScanPreservesTheNeededMiddleRange()
    {
        var store = Store(new() { MaxSegmentLocations = 1, MaxViewBytes = 468 });
        var a = await WriteAsync(1, Sha, [[1], [2], [3]]);
        var generation = (await IndexRebuilder.RebuildAsync(store, [a])).Catalog;
        var keys = generation.Entries.ToArray()
            .Select(s => new ChunkObjectKey(Sha, new(s.Segment.First))).ToArray();
        var view = new GlobalIndex(store, generation, reuseImages: true);
        for (int i = 0; i < 4; ++i)
        {
            var seen = new List<ChunkObjectKey>();
            view.BatchLocate(keys, (_, hit) => seen.Add(hit.Frame.Key));
            Assert.Equal(keys, seen);
            Assert.Equal(3 + 2 * i, view.SegmentsOpened);
            Assert.Equal(i, view.SpareHits);
            Assert.Equal(468, view.ResidentImageBytes);
        }
        // A sparse request skipping the middle range must let it go.
        view.BatchLocate([keys[0], keys[2]], (_, _) => { });
        Assert.Equal(10, view.SegmentsOpened);
        Assert.Equal(4, view.SpareHits);
    }

    [Fact]
    public async Task CachedImagesArePrivateToOnePinAndNeverUsedForAdmission()
    {
        var writer = Store(new() { MaxSegmentLocations = 1 });
        var store = Store(new() { MaxSegmentLocations = 2, MaxViewBytes = 702 });
        var a = await WriteAsync(1, Sha, [[1], [2]]);
        var b = await WriteAsync(2, Sha, [[1]]);
        var layer = (await IndexRebuilder.RebuildAsync(writer, [a])).Catalog;
        var delta = (await IndexRebuilder.RebuildAsync(store, [b])).Catalog;
        var combined = IndexRebuilder.AddDelta(store, layer.Id, delta.Id);
        var warmed = new GlobalIndex(store, combined, reuseImages: true);
        warmed.VisitAll(_ => { });
        Assert.Equal(702, warmed.ResidentImageBytes);
        Assert.Equal(3, warmed.SegmentsOpened);
        File.Delete(store.PathOf(layer.Entries[0].Segment.Id));
        Assert.Equal(2, warmed.Locate(Key([1])).Length);
        Assert.Single(warmed.Locate(Key([2])));
        Assert.Equal(3, warmed.SegmentsOpened);
        Assert.Throws<FileNotFoundException>(() => store.Validate(combined));
        Assert.Throws<FileNotFoundException>(() => Read(store, combined).VisitAll(_ => { }));
        Assert.Single(new GlobalIndex(store, delta, reuseImages: true).Locate(Key([1])));
    }

    [Fact]
    public async Task StableLevelsAndDeltaResolveAllCopiesInDeterministicOrder()
    {
        var store = Store();
        var slots = new List<SegmentSlot>();
        for (int i = 0; i < 4; ++i)
        {
            var a = await WriteAsync(i + 1, Sha, [[17]]);
            var item = (await IndexRebuilder.RebuildAsync(store, [a])).Catalog;
            slots.Add(new(i < 2 ? 0 : i - 1, item.Entries[0].Segment));
        }
        var generation = IndexCatalog.Create(slots.ToArray(), null, store.Limits);
        store.Put(generation);
        Assert.True(store.TryAdvance(generation.Id));
        var expected = slots.Select(s => store.OpenSegment(s.Segment).PackAt(0)).ToArray();
        var view = Read(store, generation);
        Assert.Equal(expected, view.Locate(Key([17])).Select(h => h.Pack));
        Assert.Equal(4, view.SegmentsOpened);
        Assert.Throws<IndexLimitException>(() =>
            Read(Store(new() { MaxCopiesPerKey = 3 }), generation).Locate(Key([17])));
        var next = IndexRebuilder.Compact(store, generation.Id).Catalog;
        Assert.True(store.TryAdvance(next.Id));
        Assert.Equal(2, next.Entries.Length);
        Assert.Equal(slots[^1], next.Entries[1]);
        Assert.Equal(4, Read(store, next).Locate(Key([17])).Length);
    }
}
