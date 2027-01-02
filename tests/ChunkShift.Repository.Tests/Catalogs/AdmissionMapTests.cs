using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;
using static ChunkShift.Repository.Tests.Packs.PackFixtures;

namespace ChunkShift.Repository.Tests.Catalogs;

public sealed class AdmissionMapTests : IDisposable
{
    private readonly string _root = Directory.CreateTempSubdirectory("admission-map-").FullName;
    private static readonly IndexLimits Policy = new() { SortRows = 1, MergeFanIn = 2 };

    [Theory]
    [InlineData(11, 4)]
    [InlineData(144, 9)]
    [InlineData(145, 21)]
    public async Task ShuffledPacksAndAlternatesMatchExternalValidation(int seed, int partition)
    {
        var limits = Policy with { MaxSegmentLocations = partition, SortRows = 6 };
        var store = new IndexStore(_root, limits);
        var sources = new List<IndexSource>();
        var random = new Random(seed);
        for (byte i = 0; i < 3; ++i)
        {
            string path = Path.Combine(_root, $"{i}.pack");
            using var output = File.Create(path);
            var id = new PackId(Key([i]).ChunkId.Value);
            using var writer = PackWriter.ForFixture(output, Sha, Limits, Limits.MaxPhysicalBytes, id);
            byte[][] payload = [[], [99], [i, 1], [i, 2], [i, 3], [i, 4], [i, 5]];
            random.Shuffle(payload);
            foreach (var bytes in payload) await writer.AppendAsync(PackInput.Raw(bytes, Key(bytes), Limits));
            sources.Add(new(path, await writer.CompleteAsync()));
        }

        var build = await IndexRebuilder.RebuildAsync(store, sources);
        var baseline = store.Validate(build.Catalog);
        var members = new HashSet<PackId>();
        var hits = new List<IndexHit>();
        var mapped = store.Validate(build.Catalog, p => Assert.True(members.Add(p.PackId)), default,
            checked(8 * (int)build.Catalog.Locations), hits.Add);
        Assert.Equal(baseline with { Runs = 0, SpillBytesWritten = 0, PeakTemporaryBytes = 0 }, mapped);
        Assert.Equal(build.DecodedBytes, mapped.DecodedBytes);
        Assert.Equal(build.Packs, members.Count);
        var expected = new List<IndexHit>();
        new GlobalIndex(store, build.Catalog).VisitAll(expected.Add);
        Assert.Equal(expected, hits);
    }

    // Each distinct key has a separate, valid segment. Physical ordinal 2
    // stores zero bytes and shares its offset with the next frame.
    private static IndexCatalog Split(IndexStore store, int[] order, int middle = 65)
    {
        int[] offsets = [64, middle, 67, 67], lengths = [1, 2, 0, 3];
        var pack = new PackDescriptor(Id, default, Sha, PackLayout.Measure(6, 4).PhysicalBytes, 4);
        var packs = new Dictionary<PackId, PackDescriptor> { [Id] = pack };
        var keys = Enumerable.Range(0, order.Length).Select(i => Key([(byte)i])).ToArray();
        Array.Sort(keys, IndexOrder.Compare);
        var slots = new SegmentSlot[order.Length];
        for (int i = 0; i < order.Length; ++i)
        {
            int n = order[i];
            var frame = new PackLocation(keys[i], n, offsets[n], lengths[n], lengths[n], 0, PackEncoding.Raw);
            var segment = IndexSegment.Create([new(Id, frame)], packs, store.Limits);
            store.Put(segment);
            slots[i] = new(1, segment.Descriptor);
        }
        return IndexCatalog.Create(slots, null, store.Limits);
    }

    [Fact]
    public void OneByteBelowReservationUsesTheBoundedSorter()
    {
        var store = new IndexStore(_root, Policy);
        var catalog = Split(store, [3, 2, 1, 0]);
        var baseline = store.Validate(catalog);
        Assert.True(baseline.Runs > 0);
        Assert.Equal(baseline, store.Validate(catalog, null, default, 31));
        var noSpill = new IndexStore(_root, Policy with { MaxTemporaryBytes = 0 });
        Assert.Throws<IndexLimitException>(() => noSpill.Validate(catalog, null, default, 31));
        var mapped = noSpill.Validate(catalog, null, default, 32);
        Assert.Equal(0, mapped.Runs);
        Assert.Equal(6, mapped.DecodedBytes);
    }

    [Theory]
    [InlineData((long)uint.MaxValue)]
    [InlineData(1L << 32)]
    [InlineData((1L << 32) + PackLayout.FixedBytes + 5 * PackLayout.IndexStride)]
    public void FullPackWidthSelectsTheMapBeforeAnyOffsetIsNarrowed(long physical)
    {
        const int block = 1 << 30;
        var limits = Policy with
        {
            Pack = Limits with
            {
                MaxPhysicalBytes = 1L << 33, MaxDecodedBytes = 1L << 33,
                MaxRawBytes = block, MaxStoredBytes = block
            }
        };
        var store = new IndexStore(_root, limits);
        // Index-only fixture. Four large raw frames followed by an empty one.
        // Visit the last offset first, including one case above UInt32.MaxValue.
        long payload = physical - PackLayout.FixedBytes - 5 * PackLayout.IndexStride;
        var id = new PackId(Key([11]).ChunkId.Value);
        var pack = new PackDescriptor(id, default, Blake, physical, 5);
        var keys = Enumerable.Range(0, 5).Select(i => Key([(byte)i], Blake)).ToArray();
        Array.Sort(keys, IndexOrder.Compare);
        var rows = new RebuiltLocation[5];
        for (int i = 0; i < rows.Length; ++i)
        {
            int ordinal = 4 - i;
            long start = Math.Min((long)ordinal * block, payload);
            int length = (int)Math.Min(payload - start, block);
            rows[i] = new(id, new(keys[i], ordinal, PackLayout.HeaderBytes + start, length, length, 0, PackEncoding.Raw));
        }
        var segment = IndexSegment.Create(rows, new Dictionary<PackId, PackDescriptor> { [id] = pack }, limits);
        store.Put(segment);
        var catalog = IndexCatalog.Create([new(1, segment.Descriptor)], null, limits);
        var result = store.Validate(catalog, null, default, 40);
        Assert.Equal(payload, result.DecodedBytes);
        if (physical <= uint.MaxValue)
        {
            Assert.Equal(0, result.Runs);
            return;
        }

        Assert.True(result.Runs > 0);
        Assert.Equal(store.Validate(catalog), result);
        // The large pack sorts at full width, leaving space for the smaller SHA pack.
        var small = Split(store, [3, 2, 1, 0]);
        var mixed = IndexCatalog.Create([.. catalog.Entries, .. small.Entries], null, limits);
        var combined = store.Validate(mixed, null, default, 40);
        Assert.Equal(result.SpillBytesWritten, combined.SpillBytesWritten);
        Assert.Equal(payload + 6, combined.DecodedBytes);
    }

    [Fact]
    public void MixedCoverageKeepsEachPackOnOnePathAndChecksBoth()
    {
        var store = new IndexStore(_root, Policy);
        // Both packs have the same four logical keys in reverse physical order.
        var left = Split(store, [3, 2, 1, 0]);
        var otherId = new PackId(Key([11]).ChunkId.Value);
        var other = new PackDescriptor(otherId, default, Sha, PackLayout.Measure(6, 4).PhysicalBytes, 4);
        var descriptors = new Dictionary<PackId, PackDescriptor> { [otherId] = other };
        var right = new List<SegmentSlot>();
        foreach (var slot in left.Entries)
        {
            var frame = store.OpenSegment(slot.Segment).Frame(0);
            var copy = IndexSegment.Create([new(otherId, frame)], descriptors, Policy);
            store.Put(copy);
            right.Add(new(2, copy.Descriptor));
        }
        var both = IndexCatalog.Create([.. left.Entries, .. right], null, Policy);
        var partial = store.Validate(both, null, default, 32);
        var external = store.Validate(both);
        Assert.True(partial.Runs > 0 && partial.Runs < external.Runs);
        Assert.Equal(0, store.Validate(both, null, default, 64).Runs);
        Assert.Equal(12, partial.DecodedBytes);
        Assert.Equal(8, partial.Locations);

        // An offset overlapping the previous frame in the overflow pack must still fail.
        var bad = store.OpenSegment(right[1].Segment).Frame(0) with { Offset = 66 };
        var broken = IndexSegment.Create([new(otherId, bad)], descriptors, Policy);
        store.Put(broken);
        right[1] = new(2, broken.Descriptor);
        var invalid = IndexCatalog.Create([.. left.Entries, .. right], null, Policy);
        Assert.Throws<InvalidDataException>(() => store.Validate(invalid, null, default, 32));
    }

    [Fact]
    public void RejectsCrossSegmentGapsRepeatsAndOverlapsInEitherMode()
    {
        var store = new IndexStore(_root, Policy);
        IndexCatalog[] bad =
        [
            Split(store, [3, 2, 1, 0], 64), Split(store, [3, 2, 1, 0], 66),
            Split(store, [3, 2, 2, 0]), Split(store, [1, 0, 1, 3]),
            Split(store, [0, 3, 2, 0]), Split(store, [3, 1, 0])
        ];
        foreach (var catalog in bad)
        {
            Assert.Throws<InvalidDataException>(() => store.Validate(catalog));
            Assert.Throws<InvalidDataException>(() => store.Validate(catalog, null, default, 32));
        }
    }

    [Fact]
    public void DeferredFramesCountAgainstBothDecodedBudgets()
    {
        var catalog = Split(new IndexStore(_root, Policy), [0, 3, 2, 1]);
        var exact = Policy with { MaxDecodedBytes = 6, Pack = Limits with { MaxDecodedBytes = 6 } };
        var bounded = new IndexStore(_root, exact);
        Assert.Equal(6, bounded.Validate(catalog).DecodedBytes);
        Assert.Equal(6, bounded.Validate(catalog, null, default, 32).DecodedBytes);
        IndexLimits[] below =
        [
            exact with { MaxDecodedBytes = 5 }, exact with { Pack = Limits with { MaxDecodedBytes = 5 } }
        ];
        foreach (var limit in below)
        {
            var store = new IndexStore(_root, limit);
            Assert.Throws<IndexLimitException>(() => store.Validate(catalog));
            Assert.Throws<IndexLimitException>(() => store.Validate(catalog, null, default, 32));
        }
    }

    // Index-only ranges. Give each pack a disjoint key interval and choose
    // the order in which admission encounters its one-byte physical frames.
    private static IndexCatalog Ranges(IndexStore store, (int Count, int[] Ordinals)[] packs, bool split = false)
    {
        var keys = Enumerable.Range(0, packs.Sum(p => p.Ordinals.Length))
            .Select(i => Key(BitConverter.GetBytes(i))).ToArray();
        Array.Sort(keys, IndexOrder.Compare);
        int next = 0;
        var slots = new List<SegmentSlot>();
        for (int i = 0; i < packs.Length; ++i)
        {
            var (count, order) = packs[i];
            var id = new PackId(Key([(byte)i]).ChunkId.Value);
            var pack = new PackDescriptor(id, default, Sha, PackLayout.Measure(count, count).PhysicalBytes, count);
            var descriptors = new Dictionary<PackId, PackDescriptor> { [id] = pack };
            var rows = new RebuiltLocation[order.Length];
            for (int j = 0; j < order.Length; ++j)
            {
                int n = order[j];
                rows[j] = new(id, new(keys[next++], n, PackLayout.HeaderBytes + n, 1, 1, 0, PackEncoding.Raw));
            }
            int width = split ? 1 : rows.Length;
            for (int start = 0; start < rows.Length; start += width)
            {
                var image = IndexSegment.Create(rows.AsSpan(start, width), descriptors, store.Limits);
                store.Put(image);
                slots.Add(new(1, image.Descriptor));
            }
        }
        return IndexCatalog.Create([.. slots], null, store.Limits);
    }

    [Fact]
    public void OverflowBufferExcludesAlreadyReservedPacks()
    {
        const int mapped = 8192;
        var store = new IndexStore(_root, Policy with { SortRows = 65_536, MaxTemporaryBytes = 0 });
        var catalog = Ranges(store, [(mapped, Enumerable.Range(0, mapped).Reverse().ToArray()), (2, [1, 0])]);
        long start = GC.GetAllocatedBytesForCurrentThread();
        var full = store.Validate(catalog, null, default, 8 * (mapped + 2));
        long after = GC.GetAllocatedBytesForCurrentThread();
        var partial = store.Validate(catalog, null, default, 8 * (mapped + 1));
        long delta = GC.GetAllocatedBytesForCurrentThread() - after;
        Assert.Equal(full, partial);
        Assert.Equal(0, partial.Runs);
        // Even sizing to the catalog alone would add more than 800 KiB.
        Assert.True(delta < after - start + (256 << 10));
    }

    [Fact]
    public void LaterSmallPackCanReserveAfterOverflowAndEarlierPrefixIsCountedOnce()
    {
        var store = new IndexStore(_root, Policy with { SortRows = 4, MaxTemporaryBytes = 0 });
        var catalog = Ranges(store, [(4, [0, 3, 2, 1]), (5, [4, 3, 2, 1, 0]), (2, [1, 0])]);
        var full = store.Validate(catalog, null, default, 11 * 8);
        var mixed = store.Validate(catalog, null, default, 6 * 8);
        Assert.Equal(full, mixed);
        Assert.Equal(11, mixed.DecodedBytes);
        Assert.Equal(0, mixed.Runs);
    }

    [Fact]
    public void FalseCoverageCannotTurnAnUndersizedCatalogIntoExtraSpills()
    {
        var store = new IndexStore(_root, Policy with { SortRows = 8, MaxTemporaryBytes = 0 });
        var shortCatalog = Ranges(store, [(4, [3, 2, 1, 0]), (4, [3, 2, 1])]);
        // Four mapped slots leave only two legitimate unmapped ordinals.
        // Individually valid ranges hide three omissions behind duplicates.
        var excess = Ranges(store, [(4, [3]), (2, [1, 1, 1, 1, 0])], split: true);
        foreach (var bad in new[] { shortCatalog, excess })
        {
            Assert.Throws<InvalidDataException>(() => store.Validate(bad));
            Assert.Throws<InvalidDataException>(() => store.Validate(bad, null, default, 4 * 8));
        }
    }

    [Fact]
    public void PendingRowsRespectExactSpillBudgetsAndCancellation()
    {
        const int map = 4 * 8;
        const int bytes = 3 * LocationSort.Stride;
        var limits = Policy with { SortRows = 2, MaxRuns = 2, MaxTemporaryBytes = bytes };
        var store = new IndexStore(_root, limits);
        var catalog = Ranges(store, [(4, [3, 2, 1, 0]), (4, [3, 2, 1, 0])]);
        var coverage = store.Validate(catalog, null, default, map);
        Assert.Equal(2, coverage.Runs);
        Assert.Equal(bytes, coverage.SpillBytesWritten);
        Assert.Equal(bytes, coverage.PeakTemporaryBytes);
        var smaller = new IndexStore(_root, limits with { MaxTemporaryBytes = bytes - 1 });
        Assert.Throws<IndexLimitException>(() => smaller.Validate(catalog, null, default, map));
        var fewer = new IndexStore(_root, limits with { MaxRuns = 1 });
        Assert.Throws<IndexLimitException>(() => fewer.Validate(catalog, null, default, map));
        using var cts = new CancellationTokenSource();
        int received = 0;
        Assert.Throws<OperationCanceledException>(() => store.Validate(catalog, null, cts.Token, map,
            _ => { if (++received == 7) cts.Cancel(); }));
        Assert.Equal(coverage, store.Validate(catalog, null, default, map));
    }

    [Fact]
    public void AnUnverifiedSlotCountCannotTriggerAnEagerMapAllocation()
    {
        var store = new IndexStore(_root, Policy);
        var slot = new SegmentDescriptor(default, Sha, default, Key([1]).ChunkId.Value, 1_000_000, 0, 16);
        var catalog = IndexCatalog.Create([new(1, slot)], null, Policy);
        File.WriteAllBytes(store.PathOf(slot.Id), []);
        long start = GC.GetAllocatedBytesForCurrentThread();
        Assert.Throws<InvalidDataException>(() => store.Validate(catalog, null, default, 8_000_000));
        Assert.True(GC.GetAllocatedBytesForCurrentThread() - start < 1 << 20);
    }

    public void Dispose() => Directory.Delete(_root, true);
}
