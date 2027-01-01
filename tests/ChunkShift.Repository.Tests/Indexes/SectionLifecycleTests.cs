using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Indexes.Experimental;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Indexes;

public sealed partial class IndexRecoveryTests
{
    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task RebuildAndCompactFromEnvelopesWithoutSplitFilesOrPayloads(bool blake)
    {
        var suite = blake ? Blake : Sha;
        var objects = Enumerable.Range(0, 100).Select(BitConverter.GetBytes).ToArray();
        var left = await WriteAsync(1, suite, objects);
        var right = await WriteAsync(2, suite, [objects[37]]);
        var policy = new IndexLimits { StableTargetBytes = 720, SortRows = 9, MergeFanIn = 2 };
        var baseline = Store(policy);
        var target = Store(policy, "sections");
        var first = await IndexRebuilder.RebuildAsync(baseline, [left]);
        var delta = await IndexRebuilder.RebuildAsync(baseline, [right]);
        var parent = IndexRebuilder.AddDelta(baseline, first.Catalog.Id, delta.Catalog.Id);
        var expected = IndexRebuilder.Compact(baseline, parent.Id);
        Assert.Equal(2, expected.Inputs);
        Assert.True(expected.Catalog.Entries.Length > expected.Outputs);
        var (stable, pin) = await SectionFile.RebuildAsync(target, [left]);
        var (extra, deltaPin) = await SectionFile.RebuildAsync(target, [right]);
        Assert.Equal(first.Catalog.Id, stable.Catalog.Id);
        Assert.Equal(delta.Catalog.Id, extra.Catalog.Id);
        var original = SectionFile.PathOf(target.DirectoryPath, pin);
        var bytes = File.ReadAllBytes(original);
        File.Delete(original);
        var recovered = await SectionFile.RebuildAsync(target, [left]);
        Assert.Equal(pin, recovered.Pin);
        Assert.Equal(bytes, File.ReadAllBytes(original));
        File.Delete(left.Path);
        File.Delete(right.Path);
        Directory.Delete(baseline.DirectoryPath, true);

        using var a = SectionFile.Open(target, pin, stable.Catalog.Id);
        using var b = SectionFile.Open(target, deltaPin, extra.Catalog.Id);
        Assert.Null(a.Compact(a, target));
        var (merge, result) = a.Compact(b, target)!.Value;
        Assert.Equal(expected.Catalog.Id, merge.Catalog.Id);
        Assert.Equal(expected.BytesRead, merge.BytesRead);
        Assert.Equal(expected.Outputs, merge.Outputs);
        using var compact = SectionFile.Open(target, result, merge.Catalog.Id);
        Assert.Equal(parent.Id, compact.Catalog.Parent);
        Assert.Equal(101, compact.Validate().Locations);
        Assert.Equal(2, compact.View().Locate(Key(objects[37], suite)).Length);
        Assert.Single(a.View().Locate(Key(objects[37], suite)));
        Assert.Equal(bytes, File.ReadAllBytes(original));
        Assert.All(Directory.GetFiles(target.DirectoryPath), name => Assert.EndsWith(".e2", name, StringComparison.Ordinal));
        Assert.Null(target.HeadId());
    }

    [Fact]
    public async Task CompactionRechecksEvenUntouchedSectionsAndNeverInstallsPartialOutput()
    {
        var limits = new IndexLimits { MaxSegmentLocations = 1 };
        var store = Store(limits);
        var objects = Enumerable.Range(1, 4).Select(BitConverter.GetBytes)
            .OrderBy(x => Key(x), Comparer<ChunkObjectKey>.Create(IndexOrder.Compare)).ToArray();
        var left = await SectionFile.RebuildAsync(store, [await WriteAsync(1, Sha, objects)]);
        var right = await SectionFile.RebuildAsync(store, [await WriteAsync(2, Sha, [objects[0]])]);
        var target = Store(limits with { MaxSegmentLocations = 2 }, "target");
        var path = SectionFile.PathOf(store.DirectoryPath, left.Pin);
        var original = File.ReadAllBytes(path);
        using var delta = SectionFile.Open(store, right.Pin, right.Build.Catalog.Id);
        foreach (int i in new[] { (int)(64 + left.Build.Catalog.Bytes) + 64, original.Length - 33 })
        {
            var damaged = original.ToArray();
            damaged[i] ^= 1;
            File.WriteAllBytes(path, damaged);
            using var source = SectionFile.Open(store, left.Pin, left.Build.Catalog.Id);
            Assert.Throws<InvalidDataException>(() => source.Compact(delta, target));
            Assert.Empty(Directory.GetFiles(target.DirectoryPath));
        }
        File.WriteAllBytes(path, original);
        using var good = SectionFile.Open(store, left.Pin, left.Build.Catalog.Id);
        using var cancel = new CancellationTokenSource();
        cancel.Cancel();
        Assert.Throws<OperationCanceledException>(() => good.Compact(delta, target, cancel.Token));
        Assert.Throws<IndexLimitException>(() => good.Compact(delta, Store(limits, "target")));
        var tiny = Store(target.Limits with { MaxTemporaryBytes = 1 }, "target");
        Assert.Throws<IndexLimitException>(() => good.Compact(delta, tiny));
        Assert.Empty(Directory.GetFiles(target.DirectoryPath));
    }

    [Fact]
    public async Task TighterImageBudgetAlsoAppliesToUnchangedStableRanges()
    {
        var large = Store(new() { MaxSegmentLocations = 10 });
        var objects = Enumerable.Range(1, 11).Select(BitConverter.GetBytes)
            .OrderBy(x => Key(x), Comparer<ChunkObjectKey>.Create(IndexOrder.Compare)).ToArray();
        var a = await WriteAsync(1, Sha, objects);
        var b = await WriteAsync(2, Sha, [objects[^1]]);
        var original = await IndexRebuilder.RebuildAsync(large, [a]);
        var delta = await IndexRebuilder.RebuildAsync(large, [b]);
        var parent = IndexRebuilder.AddDelta(large, original.Catalog.Id, delta.Catalog.Id);
        var tight = Store(large.Limits with { MaxViewBytes = 500 });
        var target = Store(tight.Limits, "small");
        // The two single-row inputs fit, but the untouched first range is 792 bytes.
        Assert.Equal(792, original.Catalog.Entries[0].Segment.Bytes);
        Assert.Throws<IndexLimitException>(() => IndexRebuilder.Compact(tight, parent.Id));
        Assert.Throws<IndexLimitException>(() => SectionFile.Create(tight, original.Catalog.Id, target.DirectoryPath));
        var pin = SectionFile.Create(large, original.Catalog.Id, large.DirectoryPath);
        var extra = SectionFile.Create(large, delta.Catalog.Id, large.DirectoryPath);
        using var stable = SectionFile.Open(large, pin, original.Catalog.Id);
        using var additions = SectionFile.Open(large, extra, delta.Catalog.Id);
        Assert.Throws<IndexLimitException>(() => stable.Compact(additions, target));
        Assert.Empty(Directory.GetFiles(target.DirectoryPath));
    }

    [Fact]
    public async Task SectionWriterChargesLiveSortRunsAndRejectsUnsupportedGenerations()
    {
        var a = await WriteAsync(1, Sha, [[1], [2]]);
        var b = await WriteAsync(2, Blake, [[3]]);
        var target = Store();
        await Assert.ThrowsAsync<InvalidDataException>(() => SectionFile.RebuildAsync(target, []));
        await Assert.ThrowsAsync<InvalidDataException>(() => SectionFile.RebuildAsync(target, [a, b]));
        await Assert.ThrowsAsync<InvalidDataException>(() => SectionFile.RebuildAsync(target, [a, a]));
        const int combined = 2 * 92 + 96 + 2 * 62 + 76;
        var policy = new IndexLimits { SortRows = 1, MaxTemporaryBytes = combined };
        await Assert.ThrowsAsync<IndexLimitException>(() => SectionFile.RebuildAsync(
            Store(policy with { MaxTemporaryBytes = combined - 1 }), [a]));
        Assert.Empty(Directory.GetFiles(target.DirectoryPath));
        var build = await SectionFile.RebuildAsync(Store(policy), [a]);
        Assert.Equal(combined, build.Build.PeakTemporaryBytes);
        var other = await SectionFile.RebuildAsync(target, [b]);
        using var first = SectionFile.Open(target, build.Pin, build.Build.Catalog.Id);
        using var second = SectionFile.Open(target, other.Pin, other.Build.Catalog.Id);
        Assert.Throws<InvalidDataException>(() => first.Compact(second, target));
        await Assert.ThrowsAsync<IOException>(() => SectionFile.RebuildAsync(target, [a]));
        Assert.Equal(2, first.Validate().Locations);
        Assert.Empty(Directory.GetFiles(target.DirectoryPath, "*.tmp"));
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task RepeatedSegmentRequiresAnIdenticalProjection(bool otherAddition)
    {
        var store = Store();
        var current = (await IndexRebuilder.RebuildAsync(store, [await WriteAsync(1, Sha, [[1]])])).Catalog;
        Assert.True(store.TryAdvance(current.Id));
        var d = current.Entries[0].Segment;
        var wrong = Key([2]).ChunkId.Value;
        var slots = new List<SegmentSlot> { new(0, d with { First = wrong, Last = wrong }) };
        if (otherAddition)
        {
            var other = (await IndexRebuilder.RebuildAsync(store, [await WriteAsync(2, Sha, [[2]])])).Catalog;
            slots.Insert(0, new(0, other.Entries[0].Segment));
        }
        var delta = IndexCatalog.Create(slots.ToArray(), null, store.Limits);
        store.Put(delta);
        Assert.Throws<InvalidDataException>(() => IndexRebuilder.AddDelta(store, current.Id, delta.Id));
        Assert.Equal(current.Id, store.HeadId());
        Assert.Equal(current.Id, IndexRebuilder.AddDelta(store, current.Id, current.Id).Id);
    }
}
