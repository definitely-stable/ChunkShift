using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Indexes.Experimental;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Indexes;

public sealed partial class IndexRecoveryTests
{
    private const int OneImage = 234;

    private async Task<(IndexStore Store, IndexCatalog Catalog, SectionId Pin, ChunkObjectKey[] Keys)> RangeFixture(
        int available = 8)
    {
        var store = Store(new() { StableTargetBytes = 1, MaxViewBytes = available * OneImage });
        var objects = Enumerable.Range(1, 8).Select(BitConverter.GetBytes);
        var catalog = (await IndexRebuilder.RebuildAsync(store, [await WriteAsync(1, Sha, objects)])).Catalog;
        Assert.All(catalog.Entries.ToArray(), slot => Assert.Equal(OneImage, slot.Segment.Bytes));
        var keys = catalog.Entries.ToArray().Select(e => new ChunkObjectKey(Sha, new(e.Segment.First))).ToArray();
        return (store, catalog, SectionFile.Create(store, catalog.Id, store.DirectoryPath), keys);
    }

    [Theory]
    [InlineData(702, 4, 3)]
    [InlineData(701, 4, 2)]
    [InlineData(4096, 2, 2)]
    [InlineData(4096, 1, 1)]
    [InlineData(1872, 8, 8)]
    public async Task RangesHonorBothHardLimitsAndAbsolutePositions(int bytes, int count, int width)
    {
        var (store, catalog, pin, keys) = await RangeFixture(1);
        using var sections = SectionFile.Open(store, pin, catalog.Id);
        var trace = new List<SectionRange>();
        var reader = new SectionFile.RangeReader(sections, bytes, count, trace: trace.Add);
        ChunkObjectKey[] queries = [Key([1], Blake), .. keys];
        var expected = new List<(int, IndexHit)>();
        Read(store, catalog).BatchLocate(queries, (i, hit) => expected.Add((i, hit)));
        var actual = new List<(int, IndexHit)>();
        reader.BatchLocate(queries, (i, hit) => actual.Add((i, hit)));
        Assert.Equal(expected, actual);
        Assert.Equal(keys.Length, reader.SegmentsOpened);
        Assert.Equal(OneImage, reader.MaximumResidentBytes);
        Assert.Equal(OneImage, reader.ResidentImageBytes);
        Assert.Equal(OneImage * keys.Length, reader.BytesOpened);
        Assert.Equal((keys.Length + width - 1) / width, trace.Count);
        for (int i = 0; i < trace.Count; ++i)
        {
            int first = i * width, size = Math.Min(width, keys.Length - first);
            Assert.Equal(new SectionRange(first, size, sections.DirectoryBytes + first * OneImage, size * OneImage),
                trace[i]);
        }
        Assert.Equal(sections.Bytes, trace[^1].Offset + trace[^1].Bytes);
    }

    [Fact]
    public async Task RangesDoNotBridgeMissingQueriesOrResidentSlots()
    {
        var (store, catalog, pin, keys) = await RangeFixture();
        using var sections = SectionFile.Open(store, pin, catalog.Id);
        var trace = new List<SectionRange>();
        var reader = new SectionFile.RangeReader(sections, 4096, 8, reuseImages: true, trace: trace.Add);
        reader.BatchLocate(new[] { keys[0], keys[2], keys[4], keys[6] }, (i, hit) =>
            Assert.Equal(keys[2 * i], hit.Frame.Key));
        Assert.Equal([0, 2, 4, 6], trace.Select(r => r.First));
        trace.Clear();
        reader.BatchLocate(keys, (i, hit) => Assert.Equal(keys[i], hit.Frame.Key));
        Assert.Equal([1, 3, 5, 7], trace.Select(r => r.First));
        Assert.All(trace, r => Assert.Equal(1, r.Count));
        Assert.Equal(4, reader.SpareHits);
        trace.Clear();
        reader.BatchLocate(keys, (i, hit) => Assert.Equal(keys[i], hit.Frame.Key));
        Assert.Empty(trace);
        Assert.Equal(12, reader.SpareHits);
        Assert.Equal(8 * OneImage, reader.ResidentImageBytes);
        Assert.Equal(8 * OneImage, reader.BytesOpened);
    }

    [Fact]
    public async Task UnderPressureOnlyTheRemainingUncachedRunsAreRequested()
    {
        var (store, catalog, pin, keys) = await RangeFixture(3);
        using var sections = SectionFile.Open(store, pin, catalog.Id);
        var trace = new List<SectionRange>();
        var reader = new SectionFile.RangeReader(sections, 4096, 8, reuseImages: true, trace: trace.Add);
        reader.BatchLocate(keys, (i, hit) => Assert.Equal(keys[i], hit.Frame.Key));
        Assert.Equal(8, Assert.Single(trace).Count);
        trace.Clear();
        reader.BatchLocate(keys, (i, hit) =>
        {
            Assert.True(reader.ResidentImageBytes <= 3 * OneImage);
            Assert.Equal(keys[i], hit.Frame.Key);
        });
        Assert.Equal([0, 7], trace.Select(r => r.First));
        Assert.Equal([5, 1], trace.Select(r => r.Count));
        Assert.Equal(2, reader.SpareHits);
        Assert.Equal(14 * OneImage, reader.BytesOpened);
    }

    [Theory]
    [InlineData(2)]
    [InlineData(5)]
    [InlineData(8)]
    public async Task EverySubsetMatchesTheSeparateReaderAcrossChangingCacheState(int capacity)
    {
        var (store, catalog, pin, keys) = await RangeFixture(capacity);
        using var sections = SectionFile.Open(store, pin, catalog.Id);
        var separate = new List<SectionRange>();
        var spans = new List<SectionRange>();
        var baseline = sections.View(true, separate.Add);
        var joined = new SectionFile.RangeReader(sections, 3 * OneImage, 4, true, spans.Add);

        for (int step = 0; step < 256; ++step)
        {
            // Odd multiplier visits every eight-bit mask exactly once.
            int mask = step * 149 & 255;
            var query = keys.Where((_, i) => (mask & 1 << i) != 0).ToArray();
            separate.Clear();
            spans.Clear();
            var expected = new List<(int, IndexHit)>();
            var actual = new List<(int, IndexHit)>();
            baseline.BatchLocate(query, (i, hit) => expected.Add((i, hit)));
            joined.BatchLocate(query, (i, hit) => actual.Add((i, hit)));
            Assert.Equal(expected, actual);
            Assert.Equal(separate.Select(r => r.First),
                spans.SelectMany(r => Enumerable.Range(r.First, r.Count)));
            Assert.Equal(baseline.SpareHits, joined.SpareHits);
            Assert.Equal(baseline.ResidentImageBytes, joined.ResidentImageBytes);
            Assert.Equal(baseline.BytesOpened, joined.BytesOpened);
            Assert.True(joined.ResidentImageBytes <= capacity * OneImage);
            foreach (var span in spans)
            {
                Assert.InRange(span.Count, 1, 3);
                Assert.Equal(span.Count * OneImage, span.Bytes);
                Assert.Equal(sections.DirectoryBytes + span.First * OneImage, span.Offset);
            }
        }
    }

    [Fact]
    public async Task InvalidQueriesAndOversizedSingletonsCauseNoFetch()
    {
        var (store, catalog, pin, keys) = await RangeFixture();
        using var sections = SectionFile.Open(store, pin, catalog.Id);
        Assert.Throws<ArgumentOutOfRangeException>(() => new SectionFile.RangeReader(sections, 0, 1));
        Assert.Throws<ArgumentOutOfRangeException>(() => new SectionFile.RangeReader(sections, int.MaxValue, 1));
        Assert.Throws<ArgumentOutOfRangeException>(() => new SectionFile.RangeReader(sections, 234, 0));
        Assert.Throws<ArgumentOutOfRangeException>(() => new SectionFile.RangeReader(sections, 234, 65));
        var trace = new List<SectionRange>();
        var reader = new SectionFile.RangeReader(sections, 233, 8, trace: trace.Add);
        reader.BatchLocate(ReadOnlyMemory<ChunkObjectKey>.Empty, (_, _) => Assert.Fail());
        reader.BatchLocate(new[] { Key([99]) }, (_, _) => Assert.Fail());
        Assert.Throws<ArgumentException>(() =>
            reader.BatchLocate(new[] { keys[1], keys[0] }, (_, _) => Assert.Fail()));
        Assert.Throws<ArgumentException>(() =>
            reader.BatchLocate(new[] { keys[1], keys[1] }, (_, _) => Assert.Fail()));
        Assert.Throws<IndexLimitException>(() => reader.BatchLocate(keys, (_, _) => Assert.Fail()));
        Assert.Empty(trace);
        Assert.Equal(0, reader.BytesOpened);
    }

    [Fact]
    public async Task CancellationFailureAndReentryCannotLeakAResponseIntoTheNextBatch()
    {
        var (store, catalog, pin, keys) = await RangeFixture();
        using var sections = SectionFile.Open(store, pin, catalog.Id);
        var trace = new List<SectionRange>();
        var reader = new SectionFile.RangeReader(sections, 4096, 8, trace: trace.Add);
        using var cancel = new CancellationTokenSource();
        Assert.Throws<OperationCanceledException>(() => reader.BatchLocate(keys, (i, _) =>
        {
            Assert.Equal(0, i);
            cancel.Cancel();
        }, cancel.Token));
        Assert.Equal(8, Assert.Single(trace).Count);
        Assert.Equal(OneImage, reader.BytesOpened);
        Assert.Throws<IOException>(() => reader.BatchLocate(keys.AsMemory(1), (_, _) => throw new IOException()));
        Assert.Equal(7, trace[^1].Count);
        int emitted = 0;
        reader.BatchLocate(keys, (i, hit) =>
        {
            if (i == 0) Assert.Throws<InvalidOperationException>(() => reader.BatchLocate(keys, (_, _) => Assert.Fail()));
            Assert.Equal(keys[emitted++], hit.Frame.Key);
        });
        Assert.Equal(8, emitted);
        Assert.Equal(8, trace[^1].Count);
        Assert.Equal(10 * OneImage, reader.BytesOpened);
    }

    [Fact]
    public async Task DamagedMiddleSectionStopsEmissionAndIsNeverCached()
    {
        var (store, catalog, pin, keys) = await RangeFixture();
        string path = SectionFile.PathOf(store.DirectoryPath, pin);
        var data = File.ReadAllBytes(path);
        data[64 + catalog.Bytes + 2 * OneImage - 33] ^= 1;
        File.WriteAllBytes(path, data);
        using var sections = SectionFile.Open(store, pin, catalog.Id);
        var trace = new List<SectionRange>();
        var reader = new SectionFile.RangeReader(sections, 4096, 8, reuseImages: true, trace: trace.Add);
        var positions = new List<int>();
        Assert.Throws<InvalidDataException>(() => reader.BatchLocate(keys, (i, _) => positions.Add(i)));
        Assert.Equal([0], positions);
        Assert.Equal(8, Assert.Single(trace).Count);
        Assert.Equal(1, reader.SegmentsOpened);
        Assert.Throws<InvalidDataException>(() => reader.BatchLocate(keys.AsMemory(1, 1), (_, _) => Assert.Fail()));
        Assert.Equal(new SectionRange(1, 1, sections.DirectoryBytes + OneImage, OneImage), trace[^1]);
        reader.BatchLocate(keys.AsMemory(2), (i, hit) => Assert.Equal(keys[i + 2], hit.Frame.Key));
        Assert.Equal(new SectionRange(2, 6, sections.DirectoryBytes + 2 * OneImage, 6 * OneImage), trace[^1]);
        Assert.Throws<InvalidDataException>(() => sections.Validate());
    }
}
