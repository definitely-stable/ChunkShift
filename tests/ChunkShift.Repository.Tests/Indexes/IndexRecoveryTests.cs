using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Indexes;

public sealed partial class IndexRecoveryTests : IDisposable
{
    private readonly string _root = Directory.CreateTempSubdirectory("index-tests-").FullName;

    private IndexStore Store(IndexLimits? options = null, string name = "index") =>
        new(Path.Combine(_root, name), options ?? new() { SortRows = 8, MergeFanIn = 3 });

    private async Task<IndexSource> WriteAsync(int number, HashSuiteId suite, IEnumerable<byte[]> objects,
        bool compress = false)
    {
        string path = Path.Combine(_root, $"{number}.pack");
        using var output = File.Create(path);
        var id = new PackId(Hash256.FromBytes(SHA256.HashData(BitConverter.GetBytes(number))));
        using var writer = PackWriter.ForFixture(output, suite, Limits, Limits.MaxPhysicalBytes, id);
        using var encoder = new PackEncoder(Limits, 3);
        foreach (var raw in objects)
        {
            var key = Key(raw, suite);
            await writer.AppendAsync(compress ? encoder.Prepare(raw, key) : PackInput.Raw(raw, key, Limits));
        }
        return new(path, await writer.CompleteAsync());
    }

    private static GlobalIndex Read(IndexStore store, IndexCatalog catalog) => new(store, store.OpenCatalog(catalog.Id));

    [Fact]
    public void SortCapacityIsBoundedByBothTheCountAndTheRunLimit()
    {
        var limits = new IndexLimits { SortRows = 8 };
        Assert.Equal(1, limits.ForSort(0).SortRows);
        Assert.Equal(2, limits.ForSort(2).SortRows);
        Assert.Same(limits, limits.ForSort(8));
        Assert.Same(limits, limits.ForSort(long.MaxValue));
        Assert.Throws<ArgumentOutOfRangeException>(() => limits.ForSort(-1));
        Assert.Equal(8, limits.SortRows);
    }

    [Theory]
    [InlineData(0)]
    [InlineData(2)]
    [InlineData(8)]
    [InlineData(9)]
    public async Task KnownFrameCountsProduceIdenticalIndexBytesAndSpillVolumes(int count)
    {
        IndexSource[] inputs = count == 0 ? [] :
            [await WriteAsync(1, Sha, Enumerable.Range(0, count).Select(BitConverter.GetBytes))];
        var original = await IndexRebuilder.RebuildAsync(Store(), inputs);
        var sized = await IndexRebuilder.RebuildAsync(Store(name: "sized"), inputs, null, count, default);
        Assert.Equal(original.Catalog.Id, sized.Catalog.Id);
        Assert.Equal(original.Runs, sized.Runs);
        Assert.Equal(original.SpillBytesWritten, sized.SpillBytesWritten);
        Assert.Equal(count > 8, sized.Runs > 0);
    }

    [Theory]
    [InlineData(1)]
    [InlineData(3)]
    public async Task ARequestedCountCannotTruncateOrInventVerifiedLocations(int expected)
    {
        var store = Store();
        var input = await WriteAsync(1, Sha, [[1], [2]]);
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            IndexRebuilder.RebuildAsync(store, [input], null, expected, default));
        Assert.Empty(Directory.GetFiles(store.DirectoryPath, "*.gic"));
        Assert.Null(store.HeadId());
    }

    [Fact]
    public async Task RebuildReproducesEveryVerifiedLocationAcrossPartitionsAndSuites()
    {
        byte[] empty = [], shared = new byte[4096];
        IndexSource[] inputs =
        [
            await WriteAsync(2, Sha, [empty, shared, [1], [2], [3], [4], [5]]),
            await WriteAsync(1, Blake, [[3], shared, empty]),
            await WriteAsync(3, Sha, [[8], [7], shared, [1], empty], true),
            await WriteAsync(4, Sha, [[1], [4], shared], true)
        ];
        var limits = new IndexLimits { MaxSegmentLocations = 4, SortRows = 2, MergeFanIn = 2 };
        var store = Store(limits);
        var build = await IndexRebuilder.RebuildAsync(store, inputs);
        Assert.Null(store.HeadId());
        Assert.Equal(4, build.Packs);
        Assert.True(build.Runs > 9);
        Assert.Equal(2, build.PeakRunReaders);
        Assert.True(build.Catalog.Entries.Length > 2);
        Assert.True(store.TryAdvance(build.Catalog.Id));
        var view = Read(store, build.Catalog);
        var expected = await PackRebuilder.RebuildAsync(inputs.Select(s => s.Path), Limits, new());
        Assert.Equal(expected.DecodedBytes, build.DecodedBytes);
        Assert.Equal(expected.PhysicalBytes, build.PhysicalBytes);
        var rows = expected.Locations.Order(Comparer<RebuiltLocation>.Create(IndexOrder.Compare)).ToArray();
        var keys = rows.Select(r => r.Frame.Key).Append(Key([99])).Distinct()
            .Order(Comparer<ChunkObjectKey>.Create(IndexOrder.Compare)).ToArray();
        var actual = new List<RebuiltLocation>();
        view.BatchLocate(keys, (i, hit) =>
        {
            Assert.Equal(keys[i], hit.Frame.Key);
            Assert.Contains(hit.Pack, expected.Packs);
            actual.Add(new(hit.Pack.PackId, hit.Frame));
        });
        Assert.Equal(rows, actual);
        Assert.Equal(build.Catalog.Entries.Length, view.SegmentsOpened);
        foreach (var key in keys)
        {
            var all = view.Locate(key);
            Assert.Equal(rows.Where(x => x.Frame.Key == key),
                all.Select(hit => new RebuiltLocation(hit.Pack.PackId, hit.Frame)));
        }
        Assert.Equal(3, view.Locate(Key(shared)).Length);
        Assert.Single(view.Locate(Key(shared, Blake)));
        Assert.Empty(view.Locate(new(Blake, Key(shared).ChunkId)));
        Assert.Contains(actual, item => item.Frame.Encoding == PackEncoding.ZstdSingleChunk);
        var rebuilt = await IndexRebuilder.RebuildAsync(Store(limits with { SortRows = 100 }, "fresh"), inputs.Reverse());
        Assert.Equal(0, rebuilt.Runs);
        Assert.Equal(build.Catalog.Id, rebuilt.Catalog.Id);
        Assert.Equal(build.Catalog.Entries.ToArray(), rebuilt.Catalog.Entries.ToArray());

        // Losing a derived file is recoverable from the same explicit set.
        var first = store.PathOf(build.Catalog.Entries[0].Segment.Id);
        File.Delete(first);
        Assert.Throws<FileNotFoundException>(() => store.Validate(build.Catalog));
        Assert.Equal(build.Catalog.Id, (await IndexRebuilder.RebuildAsync(store, inputs.Reverse())).Catalog.Id);
        store.Validate(store.OpenCatalog(build.Catalog.Id));
    }

    [Fact]
    public async Task SortedBatchIsExactAtGapsAcrossManySegmentsAndAlternates()
    {
        var objects = Enumerable.Range(0, 3600).Select(BitConverter.GetBytes).ToArray();
        var inputs = new List<IndexSource>();
        for (int p = 1; p <= 5; ++p)
            inputs.Add(await WriteAsync(p, Sha, objects.Where((_, i) => i % p == 0).Reverse()));
        var store = Store(new() { MaxSegmentLocations = 431, SortRows = 103, MergeFanIn = 5 });
        var catalog = (await IndexRebuilder.RebuildAsync(store, inputs)).Catalog;
        store.Validate(catalog);
        var expected = (await PackRebuilder.RebuildAsync(inputs.Select(p => p.Path), Limits, new()))
            .Locations.ToLookup(x => x.Frame.Key);
        var all = Enumerable.Range(0, 4100).Select(i => Key(BitConverter.GetBytes(i)))
            .Order(Comparer<ChunkObjectKey>.Create(IndexOrder.Compare)).ToArray();
        foreach (var stride in new[] { 1, 2, 31, 32, 33, 99, 233, 1000, 4099 })
        {
            var view = Read(store, catalog);
            var keys = all.Where((_, i) => i % stride == 0).ToArray();
            var results = new List<(int, RebuiltLocation)>();
            view.BatchLocate(keys, (q, hit) => results.Add((q, new(hit.Pack.PackId, hit.Frame))));
            Assert.Equal(keys.SelectMany((k, i) => expected[k].Select(r => (i, r))), results);
            Assert.InRange(view.SegmentsOpened, 1, catalog.Entries.Length);
        }
        var fresh = Read(store, catalog);
        fresh.BatchLocate([], (_, _) => Assert.Fail());
        Assert.Equal(0, fresh.SegmentsOpened);
        Assert.Throws<ArgumentException>(() => fresh.BatchLocate([all[1], all[0]], (_, _) => Assert.Fail()));
        Assert.Throws<ArgumentException>(() => fresh.BatchLocate([all[0], all[0]], (_, _) => Assert.Fail()));
        Assert.Equal(0, fresh.SegmentsOpened);
        var point = objects[42];
        var key = Key(point);
        Assert.NotEmpty(fresh.Locate(key));
        Assert.Equal(1, fresh.SegmentsOpened);
        Assert.NotEmpty(fresh.Locate(key));
        Assert.Equal(1, fresh.SegmentsOpened);
        using var cancelled = new CancellationTokenSource();
        Assert.Throws<OperationCanceledException>(() => fresh.BatchLocate(all, (_, _) => cancelled.Cancel(), cancelled.Token));
        Assert.Throws<InvalidOperationException>(() => fresh.BatchLocate([key], (_, _) => fresh.Locate(key)));
        Assert.NotEmpty(fresh.Locate(key));
    }

    [Fact]
    public async Task ExplicitMembershipAndPinnedDescriptorPreventSubstitution()
    {
        var store = Store();
        var input = await WriteAsync(1, Sha, [[1], [2]]);
        var original = await IndexRebuilder.RebuildAsync(store, [input]);
        Assert.True(store.TryAdvance(original.Catalog.Id));
        var orphan = await WriteAsync(9, Sha, [[9]]);
        Assert.Empty(Read(store, original.Catalog).Locate(Key([9])));
        await Assert.ThrowsAsync<ArgumentException>(() =>
            IndexRebuilder.RebuildAsync(store, [new(orphan.Path + ".tmp")]));
        await Assert.ThrowsAsync<InvalidDataException>(() => IndexRebuilder.RebuildAsync(store, [input, input]));
        await WriteAsync(1, Sha, [[3], [4]]);
        await Assert.ThrowsAsync<PackDescriptorMismatchException>(() => IndexRebuilder.RebuildAsync(store, [input]));
        byte[] data = File.ReadAllBytes(input.Path);
        data[64] ^= 1;
        File.WriteAllBytes(input.Path, data);
        await Assert.ThrowsAsync<InvalidDataException>(() => IndexRebuilder.RebuildAsync(store, [new(input.Path)]));
        Assert.Equal(original.Catalog.Id, store.HeadId());
        Assert.Empty(Directory.GetFiles(store.DirectoryPath, "*.tmp"));
        Assert.Single(Read(store, original.Catalog).Locate(Key([1])));
    }

    [Fact]
    public async Task ExternalSortAccountsForAllLiveFilesAndPreservesBoundaries()
    {
        var input = await WriteAsync(1, Sha, [[1], [2], [3], [4]]);
        var limits = new IndexLimits
        {
            SortRows = 1, MergeFanIn = 2, MaxRuns = 5, MaxTemporaryBytes = 6 * 92,
            MaxLocations = 4, MaxSegmentLocations = 2, MaxSegmentBytes = 96 + 62 * 2 + 76, MaxSegments = 2,
            MaxPacks = 1, MaxDecodedBytes = 4, MaxPhysicalBytes = 168 + 4 * 61
        };
        var store = Store(limits);
        var result = await IndexRebuilder.RebuildAsync(store, [input]);
        Assert.Equal(2, result.Catalog.Entries.Length);
        Assert.Equal(6, result.Runs);
        Assert.Equal(8 * 92, result.SpillBytesWritten);
        Assert.Equal(6 * 92, result.PeakTemporaryBytes);
        Assert.True(store.TryAdvance(result.Catalog.Id));
        foreach (var bad in new[]
        {
            limits with { MaxRuns = 4 }, limits with { MaxTemporaryBytes = 6 * 92 - 1 },
            limits with { MaxSegmentBytes = limits.MaxSegmentBytes - 1 }, limits with { MaxSegments = 1 },
            limits with { MaxPacks = 0 }
        })
            await Assert.ThrowsAsync<IndexLimitException>(() => IndexRebuilder.RebuildAsync(Store(bad), [input]));
        foreach (var bad in new[]
        {
            limits with { MaxDecodedBytes = 3 }, limits with { MaxLocations = 3 },
            limits with { MaxPhysicalBytes = limits.MaxPhysicalBytes - 1 }
        })
            await Assert.ThrowsAsync<PackLimitException>(() => IndexRebuilder.RebuildAsync(Store(bad), [input]));
        Assert.Throws<IndexLimitException>(() => Read(Store(limits with { MaxViewBytes = 295 }), result.Catalog));
        Assert.Equal(result.Catalog.Id, store.HeadId());
    }

    [Fact]
    public async Task AlternateGroupCannotBeSplitOrAdmittedOverBudget()
    {
        IndexSource[] inputs = [await WriteAsync(1, Sha, [[1]]), await WriteAsync(2, Sha, [[1]])];
        var limits = new IndexLimits { MaxSegmentBytes = 96 + 62 + 34 + 2 * 76 };
        foreach (var bad in new[]
        {
            limits with { MaxSegmentLocations = 1 }, limits with { MaxCopiesPerKey = 1 },
            limits with { MaxSegmentPacks = 1 }, limits with { MaxSegmentBytes = limits.MaxSegmentBytes - 1 }
        })
            await Assert.ThrowsAsync<IndexLimitException>(() => IndexRebuilder.RebuildAsync(Store(bad), inputs));
        var build = await IndexRebuilder.RebuildAsync(Store(limits), inputs);
        var entry = Assert.Single(build.Catalog.Entries.ToArray());
        Assert.Equal(1, entry.Segment.Keys);
        Assert.Equal(1, entry.Segment.Extras);
        Assert.Equal(limits.MaxSegmentBytes, entry.Segment.Bytes);
    }

    [Theory]
    [InlineData(65)]
    [InlineData(69)]
    public void AdmissionChecksEveryFrameBoundaryAcrossDisjointRanges(int middleOffset)
    {
        var limits = new IndexLimits { SortRows = 1, MergeFanIn = 2 };
        var store = Store(limits);
        PackDescriptor descriptor = new(default, default, Sha, 168 + 3 * 63, 3);
        var packs = new Dictionary<PackId, PackDescriptor> { [descriptor.PackId] = descriptor };
        var keys = new[] { Key([1]), Key([2]), Key([3]) };
        Array.Sort(keys, IndexOrder.Compare);

        IndexCatalog Build(long middle)
        {
            var slots = new List<SegmentSlot>();
            // Reverse physical order also forces the bounded validation spill.
            for (int i = 0; i < 3; ++i)
            {
                int ordinal = 2 - i;
                long offset = ordinal == 1 ? middle : 64 + 3 * ordinal;
                PackLocation frame = new(keys[i], ordinal, offset, 3, 3, 0, PackEncoding.Raw);
                var segment = IndexSegment.Create([new(descriptor.PackId, frame)], packs, limits);
                store.Put(segment);
                slots.Add(new(1, segment.Descriptor));
            }
            var catalog = IndexCatalog.Create(slots.ToArray(), null, limits);
            store.Put(catalog);
            return catalog;
        }

        Assert.Throws<InvalidDataException>(() => store.TryAdvance(Build(middleOffset).Id));
        Assert.Null(store.HeadId());
        var valid = Build(67);
        Assert.Throws<IndexLimitException>(() => Store(limits with { MaxTemporaryBytes = 183 }).Validate(valid));
        Assert.True(store.TryAdvance(valid.Id));
    }

    public void Dispose() => Directory.Delete(_root, true);
}
