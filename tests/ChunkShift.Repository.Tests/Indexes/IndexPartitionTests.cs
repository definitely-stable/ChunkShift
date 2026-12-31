using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Indexes;

public sealed partial class IndexRecoveryTests
{
    [Theory]
    [InlineData(1)]
    [InlineData(296)]
    [InlineData(533)]
    [InlineData(1573)]
    public async Task RefinementMatchesFreshRebuildIncludingEveryCopyAndDescriptor(int target)
    {
        byte[] empty = [], shared = new byte[4096];
        var objects = Enumerable.Range(1, 150).Select(BitConverter.GetBytes).Append(shared).Append(empty).ToArray();
        IndexSource[] inputs =
        [
            await WriteAsync(1, Sha, objects.Reverse()),
            await WriteAsync(2, Blake, objects),
            await WriteAsync(3, Sha, objects.Where((_, i) => i % 2 == 0).Append(empty), true),
            await WriteAsync(4, Sha, objects.Where((_, i) => i % 3 == 0).Reverse()),
            await WriteAsync(5, Blake, [empty, shared], true)
        ];
        var store = Store(new());
        var parent = (await IndexRebuilder.RebuildAsync(store, inputs)).Catalog;
        Assert.True(store.TryAdvance(parent.Id));
        var old = Read(store, parent);
        Assert.Equal(parent.Id, IndexRebuilder.Partition(store, parent.Id).Catalog.Id);
        var profile = store.Limits with { StableTargetBytes = target };
        var fresh = (await IndexRebuilder.RebuildAsync(Store(profile, "fresh"), inputs.Reverse(), parent.Id)).Catalog;
        foreach (var source in inputs) File.Delete(source.Path);

        var writer = Store(profile);
        var result = IndexRebuilder.Partition(writer, parent.Id);
        Assert.Equal(parent.Id, store.HeadId());
        Assert.Equal(parent.Id, result.Catalog.Parent);
        Assert.Equal(fresh.Id, result.Catalog.Id);
        Assert.Equal(parent.Locations, result.Catalog.Locations);
        Assert.Equal(2, result.Inputs);
        Assert.Equal(parent.Entries.ToArray().Sum(x => x.Segment.Bytes), result.BytesRead);
        var slots = result.Catalog.Entries.ToArray();
        Assert.Equal(slots.Length, result.Outputs);
        Assert.Equal(slots.Sum(x => x.Segment.Bytes), result.BytesWritten);
        Assert.All(slots, slot => Assert.True(slot.Segment.Bytes <= target || slot.Segment.Keys == 1));
        Assert.Equal(0, IndexRebuilder.Partition(writer, parent.Id).BytesWritten);
        Assert.Equal(result.Catalog.Id, IndexRebuilder.Partition(writer, result.Catalog.Id).Catalog.Id);
        Assert.True(store.TryAdvance(result.Catalog.Id));

        var keys = objects.Append([99]).SelectMany(raw => new[] { Key(raw, Sha), Key(raw, Blake) })
            .Order(Comparer<ChunkObjectKey>.Create(IndexOrder.Compare)).ToArray();
        var expected = new List<(int, IndexHit)>();
        old.BatchLocate(keys, (i, hit) => expected.Add((i, hit)));
        var actual = new List<(int, IndexHit)>();
        var next = Read(store, result.Catalog);
        next.BatchLocate(keys, (i, hit) => actual.Add((i, hit)));
        Assert.Equal(expected, actual);
        Assert.Equal(parent.Locations, actual.Count);
        Assert.Equal(slots.Length, next.SegmentsOpened);
        Assert.Equal(result.BytesWritten, next.BytesOpened);
        Assert.Equal(old.Locate(Key(shared)), next.Locate(Key(shared)));
    }

    [Fact]
    public async Task TargetIsSoftButHardLimitsAndSlotBudgetsStillApply()
    {
        Assert.Throws<ArgumentException>(() => Store(new() { StableTargetBytes = 0 }));
        var a = await WriteAsync(1, Sha, [[1], [2]]);
        var b = await WriteAsync(2, Sha, [[1]]);
        var store = Store();
        var parent = (await IndexRebuilder.RebuildAsync(store, [a])).Catalog;
        Assert.True(store.TryAdvance(parent.Id));
        var exact = new IndexLimits { StableTargetBytes = 296 };
        Assert.Equal(parent.Id, IndexRebuilder.Partition(Store(exact), parent.Id).Catalog.Id);
        var below = exact with { StableTargetBytes = 295 };
        Assert.Throws<IndexLimitException>(() =>
            IndexRebuilder.Partition(Store(below with { MaxSegments = 1 }), parent.Id));
        Assert.Throws<IndexLimitException>(() =>
            IndexRebuilder.Partition(Store(below with { MaxSegmentBytes = 295 }), parent.Id));
        using var cancel = new CancellationTokenSource();
        cancel.Cancel();
        Assert.Throws<OperationCanceledException>(() => IndexRebuilder.Partition(Store(below), parent.Id, cancel.Token));
        Assert.Equal(2, IndexRebuilder.Partition(Store(below), parent.Id).Outputs);
        var rebuilt = await IndexRebuilder.RebuildAsync(Store(below), [a, b]);
        Assert.Contains(rebuilt.Catalog.Entries.ToArray(), x => x.Segment.Bytes == 344);
        foreach (var hard in new[] { below with { MaxSegmentBytes = 343 }, below with { MaxViewBytes = 343 } })
            await Assert.ThrowsAsync<IndexLimitException>(() => IndexRebuilder.RebuildAsync(Store(hard), [a, b]));
        Assert.Equal(parent.Id, store.HeadId());
    }

    [Fact]
    public async Task PreservesDeltaPriorityAndSuppressesIdenticalSlicesAcrossLevels()
    {
        var store = Store();
        var a = await WriteAsync(1, Sha, [[1]]);
        var b = await WriteAsync(2, Sha, [[2], [3]]);
        var c = await WriteAsync(3, Sha, [[2], [4], [5]]);
        var delta = (await IndexRebuilder.RebuildAsync(store, [c])).Catalog;
        var left = (await IndexRebuilder.RebuildAsync(store, [a])).Catalog;
        var deep = (await IndexRebuilder.RebuildAsync(store, [a, b])).Catalog;
        var mixed = IndexCatalog.Create([new(0, delta.Entries[0].Segment), left.Entries[0],
            new(2, deep.Entries[0].Segment)], null, store.Limits);
        store.Put(mixed);
        Assert.True(store.TryAdvance(mixed.Id));
        var target = Store(new() { StableTargetBytes = 1, MaxDeltas = 1 });
        var result = IndexRebuilder.Partition(target, mixed.Id);
        var entries = result.Catalog.Entries.ToArray();
        Assert.Equal(mixed.Entries[0], entries[0]);
        Assert.Equal(mixed.Entries[1], entries[1]);
        Assert.Equal(4, entries.Length);
        Assert.All(entries[2..], e => Assert.Equal(2, e.Level));
        Assert.Equal(6, result.Catalog.Locations);
        Assert.True(target.TryAdvance(result.Catalog.Id));
        var expected = Read(store, mixed).Locate(Key([2]));
        Assert.Equal(2, expected.Length);
        Assert.Equal(c.Expected, expected[0].Pack);
        Assert.Equal(expected, Read(target, result.Catalog).Locate(Key([2])));
        var compact = IndexRebuilder.Compact(target, result.Catalog.Id);
        Assert.All(compact.Catalog.Entries.ToArray(), e => Assert.Equal(1, e.Segment.Keys));
        Assert.True(target.TryAdvance(compact.Catalog.Id));
        Assert.Equal(expected, Read(target, compact.Catalog).Locate(Key([2])));
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public async Task WrongBytesOutsideQueryNeverBecomeAVerifiedWindow(bool spares)
    {
        var store = Store();
        var pack = await WriteAsync(1, Sha, [[1], [2], [3], [4], [5], [6]]);
        var parent = (await IndexRebuilder.RebuildAsync(store, [pack])).Catalog;
        Assert.True(store.TryAdvance(parent.Id));
        var writer = Store(new() { StableTargetBytes = 296 });
        var child = IndexRebuilder.Partition(writer, parent.Id).Catalog;
        Assert.Equal(3, child.Entries.Length);
        var first = child.Entries[0].Segment;
        var second = child.Entries[1].Segment;
        var a = new ChunkObjectKey(Sha, new(first.First));
        var b = new ChunkObjectKey(Sha, new(second.First));
        var path = store.PathOf(second.Id);
        byte[] valid = File.ReadAllBytes(path);
        var altered = valid.ToArray();
        altered[64 + 2 * (32 + 4 + 4 + 8 + 4 + 4) + 4] ^= 1; // second, unrequested CRC
        SHA256.HashData(altered.AsSpan(..^32), altered.AsSpan(^32));
        File.WriteAllBytes(path, altered);
        var before = Read(store, parent);
        var reader = new GlobalIndex(store, child, spares);
        Assert.Equal(before.Locate(a), reader.Locate(a));
        Assert.Equal(1, reader.SegmentsOpened);
        Assert.Equal(296, reader.BytesOpened);
        Assert.Throws<InvalidDataException>(() => reader.BatchLocate([b], (_, _) => Assert.Fail()));
        Assert.Equal(before.Locate(a), reader.Locate(a));
        Assert.Throws<InvalidDataException>(() => store.TryAdvance(child.Id));
        Assert.Throws<InvalidDataException>(() => IndexRebuilder.Partition(writer, parent.Id));
        Assert.Equal(parent.Id, store.HeadId());
        File.Delete(path);
        Assert.Throws<FileNotFoundException>(() => reader.Locate(b));
        File.WriteAllBytes(path, valid);
        Assert.Equal(before.Locate(b), reader.Locate(b));
        Assert.Equal(before.Locate(a), reader.Locate(a));
        Assert.True(store.TryAdvance(child.Id));
    }

    [Fact]
    public async Task FailedSourceAndCancelledStagingLeaveOldGenerationSelected()
    {
        var store = Store();
        var source = await WriteAsync(1, Blake, [[1], [2], [3], [4]]);
        var parent = (await IndexRebuilder.RebuildAsync(store, [source])).Catalog;
        Assert.True(store.TryAdvance(parent.Id));
        var limits = store.Limits with { StableTargetBytes = 234 };
        using var cancel = new CancellationTokenSource();
        var writer = new IndexStore(store.DirectoryPath, limits, (_, step) =>
        {
            if (step == IndexInstallPoint.Installed) cancel.Cancel();
        });
        Assert.Throws<OperationCanceledException>(() => IndexRebuilder.Partition(writer, parent.Id, cancel.Token));
        Assert.Equal(parent.Id, store.HeadId());
        store.Validate(parent);
        var path = store.PathOf(parent.Entries[0].Segment.Id);
        var bytes = File.ReadAllBytes(path);
        bytes[^1] ^= 1;
        File.WriteAllBytes(path, bytes);
        Assert.Throws<InvalidDataException>(() => IndexRebuilder.Partition(Store(limits), parent.Id));
        Assert.Equal(parent.Id, store.HeadId());
        Assert.Single(Directory.GetFiles(store.DirectoryPath, "*.gic"));
    }
}
