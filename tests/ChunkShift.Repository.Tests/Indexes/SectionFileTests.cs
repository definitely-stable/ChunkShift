using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Indexes.Experimental;
using ChunkShift.Repository.Packs;
using static System.Buffers.Binary.BinaryPrimitives;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Indexes;

public sealed partial class IndexRecoveryTests
{
    [Theory]
    [InlineData(true, false)]
    [InlineData(false, true)]
    public async Task DenseBatchesPreservePositionsAndEveryCopyAcrossSections(bool blake, bool cache)
    {
        var suite = blake ? Blake : Sha;
        var objects = Enumerable.Range(1, 200).Select(BitConverter.GetBytes).ToArray();
        var store = Store(new() { StableTargetBytes = 1200, MaxViewBytes = 40_000 });
        var catalog = (await IndexRebuilder.RebuildAsync(store, [
            await WriteAsync(1, suite, objects.Reverse()),
            await WriteAsync(2, suite, objects.Where((_, i) => i % 2 == 0)),
            await WriteAsync(3, suite, objects.Where((_, i) => i % 3 == 0))])).Catalog;
        Assert.True(catalog.Entries.Length > 10);
        Assert.True(store.TryAdvance(catalog.Id));
        var target = Store(store.Limits, "target");
        var pin = SectionFile.Create(store, catalog.Id, target.DirectoryPath);
        Assert.Throws<IOException>(() => SectionFile.Create(store, catalog.Id, target.DirectoryPath));
        Assert.Empty(Directory.GetFiles(target.DirectoryPath, "*.tmp"));
        Assert.Null(target.HeadId());
        var queries = Enumerable.Range(0, 400).Select(n => Key(BitConverter.GetBytes(n), suite))
            .Append(Key([99], blake ? Sha : Blake)).Order(Comparer<ChunkObjectKey>.Create(IndexOrder.Compare)).ToArray();
        var expected = new List<(int, IndexHit)>();
        Read(store, catalog).VisitAll(hit => expected.Add((Array.IndexOf(queries, hit.Frame.Key), hit)));
        Assert.Equal(catalog.Locations, expected.Count);
        using var sections = SectionFile.Open(target, pin, catalog.Id);
        Assert.Equal(64 + catalog.Bytes, sections.DirectoryBytes);
        Assert.Equal(64 + catalog.Bytes + catalog.Entries.ToArray().Sum(x => x.Segment.Bytes), sections.Bytes);
        Assert.Equal(store.Validate(catalog), sections.Validate());
        foreach (var view in new[] { new GlobalIndex(store, catalog, cache), sections.View(cache) })
        {
            var results = new List<(int, IndexHit)>();
            view.BatchLocate(queries, (i, hit) => results.Add((i, hit)));
            Assert.Equal(expected, results);
            Assert.Equal(catalog.Entries.Length, view.SegmentsOpened);
            Assert.Equal(sections.Bytes - sections.DirectoryBytes, view.BytesOpened);
            Assert.Throws<ArgumentException>(() => view.BatchLocate([queries[1], queries[1]], (_, _) => Assert.Fail()));
            using var cancel = new CancellationTokenSource();
            int emitted = 0;
            Assert.Throws<OperationCanceledException>(() => view.BatchLocate(queries, (_, _) =>
            {
                if (++emitted == 2) cancel.Cancel();
            }, cancel.Token));
            Assert.Equal(2, emitted);
            Assert.Throws<IOException>(() => view.BatchLocate(queries, (_, _) => throw new IOException()));
            results.Clear();
            view.BatchLocate(queries, (i, hit) => results.Add((i, hit)));
            Assert.Equal(expected, results);
            Assert.True(view.ResidentImageBytes <= view.MaximumResidentBytes);
        }
        var joined = new SectionFile.RangeReader(sections, 4800, 4, reuseImages: cache);
        var merged = new List<(int, IndexHit)>();
        joined.BatchLocate(queries, (i, hit) => merged.Add((i, hit)));
        Assert.Equal(expected, merged);
        Assert.Equal(sections.Bytes - sections.DirectoryBytes, joined.BytesOpened);
        foreach (var path in Directory.GetFiles(store.DirectoryPath, "*.gix")) File.Delete(path);
        File.Delete(store.PathOf(catalog.Id));
        Assert.Equal(catalog.Locations, sections.Validate().Locations);
    }

    [Fact]
    public async Task OnlyVerifiedSectionsAnswerIncludingMissesAndAdmissionVisitsEverySection()
    {
        var store = Store(new() { StableTargetBytes = 420 });
        var objects = Enumerable.Range(0, 40).Select(BitConverter.GetBytes).ToArray();
        var catalog = (await IndexRebuilder.RebuildAsync(store, [await WriteAsync(1, Sha, objects)])).Catalog;
        var pin = SectionFile.Create(store, catalog.Id, store.DirectoryPath);
        string path = SectionFile.PathOf(store.DirectoryPath, pin);
        var original = File.ReadAllBytes(path);
        var slots = catalog.Entries.ToArray();
        Assert.True(slots.Length > 2);
        var left = new ChunkObjectKey(Sha, new(slots[0].Segment.First));
        var right = new ChunkObjectKey(Sha, new(slots[1].Segment.Last));
        var miss = Enumerable.Range(100, 10_000).Select(n => Key(BitConverter.GetBytes(n)))
            .First(k => IndexOrder.Compare(k.ChunkId.Value, slots[1].Segment.First) > 0 && IndexOrder.Compare(k, right) < 0);
        var damaged = (byte[])original.Clone();
        damaged[64 + catalog.Bytes + slots[0].Segment.Bytes + slots[1].Segment.Bytes - 33] ^= 1;
        File.WriteAllBytes(path, damaged);
        using (var sections = SectionFile.Open(store, pin, catalog.Id))
        {
            foreach (bool cache in new[] { false, true })
            {
                var view = sections.View(cache);
                Assert.Single(view.Locate(left));
                Assert.Throws<InvalidDataException>(() => view.Locate(miss));
                int emitted = 0;
                Assert.Throws<InvalidDataException>(() => view.BatchLocate([miss, right], (_, _) => ++emitted));
                Assert.Equal(0, emitted);
                Assert.Throws<InvalidDataException>(() => view.Locate(right));
                Assert.Single(view.Locate(left));
            }
            var trace = new List<SectionRange>();
            var joined = new SectionFile.RangeReader(sections, 840, 2, trace: trace.Add);
            var results = new List<int>();
            Assert.Throws<InvalidDataException>(() =>
                joined.BatchLocate(new[] { left, miss }, (i, _) => results.Add(i)));
            Assert.Equal(2, Assert.Single(trace).Count);
            Assert.Equal([0], results);
            Assert.Throws<InvalidDataException>(() => sections.Validate());
        }
        File.WriteAllBytes(path, original);
        using var restored = SectionFile.Open(store, pin, catalog.Id);
        Assert.Empty(restored.View().Locate(miss));
        Assert.Equal(catalog.Locations, restored.Validate().Locations);
    }

    [Fact]
    public async Task SectionEnvelopeChecksBothPinsAndExactExtentsEvenForNewHeaderDigests()
    {
        var store = Store(new() { StableTargetBytes = 1 });
        var catalog = (await IndexRebuilder.RebuildAsync(store, [await WriteAsync(1, Sha, [[1], [2]])])).Catalog;
        var pin = SectionFile.Create(store, catalog.Id, store.DirectoryPath);
        string target = SectionFile.PathOf(store.DirectoryPath, pin);
        byte[] image = File.ReadAllBytes(target);
        Assert.Throws<InvalidDataException>(() => SectionFile.Open(store, pin, default));
        var wrong = new SectionId(catalog.Id.Value);
        File.WriteAllBytes(SectionFile.PathOf(store.DirectoryPath, wrong), image);
        Assert.Throws<InvalidDataException>(() => SectionFile.Open(store, wrong, catalog.Id));
        Assert.Throws<IndexLimitException>(() => SectionFile.Open(Store(store.Limits with { MaxSegments = 1 }), pin, catalog.Id));
        using var cancel = new CancellationTokenSource();
        cancel.Cancel();
        Assert.Throws<OperationCanceledException>(() => SectionFile.Open(store, pin, catalog.Id, cancel.Token));
        void Reject<T>(Action<byte[]> mutate) where T : Exception
        {
            var copy = (byte[])image.Clone();
            mutate(copy);
            var repinned = new SectionId(Hash256.FromBytes(SHA256.HashData(copy.AsSpan(0, 64))));
            File.WriteAllBytes(SectionFile.PathOf(store.DirectoryPath, repinned), copy);
            Assert.Throws<T>(() => SectionFile.Open(store, repinned, catalog.Id));
        }
        Reject<InvalidDataException>(b => b[0] ^= 1);
        Reject<NotSupportedException>(b => b[8]++);
        Reject<InvalidDataException>(b => b[10]++);
        Reject<NotSupportedException>(b => b[15]++);
        Reject<IndexLimitException>(b => WriteUInt64LittleEndian(b.AsSpan(16), ulong.MaxValue));
        Reject<InvalidDataException>(b => b[16]++);
        Reject<InvalidDataException>(b => b[24]++);
        Reject<InvalidDataException>(b => b[32]++);
        Reject<InvalidDataException>(b => b[64 + 64 + 16]++);
        File.WriteAllBytes(target, image[..63]);
        Assert.Throws<InvalidDataException>(() => SectionFile.Open(store, pin, catalog.Id));
        File.WriteAllBytes(target, [.. image, 0]);
        Assert.Throws<InvalidDataException>(() => SectionFile.Open(store, pin, catalog.Id));
        var extra = new byte[image.Length + 1];
        image.CopyTo(extra, 0);
        WriteInt64LittleEndian(extra.AsSpan(24), extra.Length);
        var longer = new SectionId(Hash256.FromBytes(SHA256.HashData(extra.AsSpan(0, 64))));
        File.WriteAllBytes(SectionFile.PathOf(store.DirectoryPath, longer), extra);
        Assert.Throws<InvalidDataException>(() => SectionFile.Open(store, longer, catalog.Id));
    }

    [Fact]
    public async Task AuthenticChildrenCannotHideAnOmittedSiblingDuringAdmission()
    {
        var store = Store(new() { StableTargetBytes = 1 });
        var complete = (await IndexRebuilder.RebuildAsync(store, [await WriteAsync(1, Sha, [[1], [2], [3]])])).Catalog;
        Assert.True(store.TryAdvance(complete.Id));
        var incomplete = IndexCatalog.Create([complete.Entries[0], complete.Entries[2]], complete.Id, store.Limits);
        store.Put(incomplete);
        var pin = SectionFile.Create(store, incomplete.Id, store.DirectoryPath);
        using var sections = SectionFile.Open(store, pin, incomplete.Id);
        Assert.Throws<InvalidDataException>(() => sections.Validate());
        Assert.Equal(complete.Id, store.HeadId());
    }

    [Fact]
    public async Task SectionsRejectWrongTopologyAndNeverPublishDamagedInputs()
    {
        var store = Store();
        var mixed = (await IndexRebuilder.RebuildAsync(store,
            [await WriteAsync(1, Sha, [[1]]), await WriteAsync(2, Blake, [[2]])])).Catalog;
        var segment = mixed.Entries[0].Segment;
        foreach (var bad in new[] { mixed, IndexCatalog.Create([], null, store.Limits),
                     IndexCatalog.Create([new(0, segment)], null, store.Limits) })
        {
            store.Put(bad);
            Assert.Throws<InvalidDataException>(() => SectionFile.Create(store, bad.Id, store.DirectoryPath));
        }
        var valid = IndexCatalog.Create([new(1, segment)], mixed.Id, store.Limits);
        store.Put(valid);
        File.WriteAllBytes(store.PathOf(segment.Id), []);
        Assert.Throws<InvalidDataException>(() => SectionFile.Create(store, valid.Id, store.DirectoryPath));
        Assert.Empty(Directory.GetFiles(store.DirectoryPath, "*.tmp"));
        Assert.Empty(Directory.GetFiles(store.DirectoryPath, "*.e2"));
        Assert.Null(store.HeadId());
    }
}
