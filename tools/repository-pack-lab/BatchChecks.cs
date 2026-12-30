using System.Buffers.Binary;
using ChunkShift.Primitives;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.PackLab;

// Untimed synthetic columns. Long common prefixes and more than two copies
// of one key are deliberately unlike the generated throughput fixtures.
internal static class BatchChecks
{
    // Two rows from the first pack and one from a preloaded second pack.
    // These physical ordinals are unshared in all three measured fixtures.
    internal static async Task ValidateGroupingAsync(PackRebuild source, LocationColumns columns, string[] paths)
    {
        ChunkObjectKey[] keys = [source.Locations[1].Frame.Key, source.Locations[2].Frame.Key,
            source.Locations[columns.Table[0].FrameCount + 1].Frame.Key];
        Array.Sort(keys, static (a, b) => LocationColumns.Compare(a.ChunkId.Value, b.ChunkId.Value));
        var probe = new LocationProbe(columns, paths, keys, BatchPlan.Sparse32);
        probe.Direct();
        var expected = probe.Project();
        using var cache = new BoundedIndexCache(columns.Table, paths, 4 << 20);
        await cache.VisitAsync(1, static _ => { });
        probe.Reset();
        await probe.ResolveAsync(cache, true, new int[2]);
        if (expected is not { Packs: 2, Locations: 3 } || probe.Project() != expected ||
            cache.Snapshot() is not { Hits: 1, Opens: 2, OldestFirst: "1,0" })
            throw new InvalidDataException("Incorrect resident-first grouping.");
        probe.Reset();
        await probe.ResolveAsync(cache, false, []);
        if (probe.Project() != expected || cache.Snapshot() is not { Hits: 3, Opens: 2, OldestFirst: "0,1" })
            throw new InvalidDataException("Incorrect pack order or group boundaries.");
    }

    internal static int Validate(BatchPlan plan = BatchPlan.Sparse32)
    {
        const int size = 4096;
        var packs = new List<PackDescriptor>();
        var rows = new List<RebuiltLocation>();
        var byKey = new Dictionary<ChunkObjectKey, List<RebuiltLocation>>();
        for (int p = 0; p < 7; ++p)
        {
            var id = new PackId(Digest(p));
            int ordinal = 0;
            for (int i = 1; i <= size; ++i)
            {
                if (p != 0 && i != 1 && i != size && i % 17 != 0) continue;
                var key = Key(2 * i);
                var location = new RebuiltLocation(id, new(key, ordinal, 64L + ordinal, 1, 1, 0, PackEncoding.Raw));
                if (!byKey.TryGetValue(key, out var group)) byKey.Add(key, group = []);
                group.Add(location);
                rows.Add(location);
                ++ordinal;
            }
            packs.Add(new(id, default, HashSuiteIds.Sha256V1, 168 + 61L * ordinal, ordinal));
        }

        var source = new PackRebuild(packs, rows, packs.Sum(p => p.PhysicalBytes), 60L * rows.Count, rows.Count);
        var columns = new LocationColumns(source);
        columns.Validate(source);
        int checks = 0;
        Check([]);
        Check([Key(2)]);
        Check([Key(2), Key(size * 2)]);
        Check([Key(0), Key(1), Key(2), Key(3), Key(4), Key(size * 2), Key(size * 2 + 1)]);
        Check([Key(1), new(HashSuiteIds.Blake3256V1, Key(2).ChunkId), Key(34), Key(35)]);
        Check([Key(0), Key(1), Key(size * 2 + 1), Key(size * 2 + 2)]);
        if (plan == BatchPlan.Gap32)
        {
            // Dense requests with 31, 32 or 33 skipped rows before an exact hit.
            foreach (int gap in new[] { 31, 32, 33 })
                Check(Enumerable.Range(gap + 1, 129).Select(i => Key(2 * i)).ToArray());
        }
        var random = new Random(145);
        foreach (int count in new[] { 2, 3, 8, 31, 32, 63, 64, 127, 128, 129, 1024 })
        {
            Check(Enumerable.Range(size, count).Select(Key).ToArray());
            for (int trial = 0; trial < 8; ++trial)
            {
                var values = new SortedSet<int>();
                while (values.Count < count) values.Add(random.Next(size * 2 + 2));
                Check(values.Select(Key).ToArray());
            }
        }
        return checks;

        void Check(ChunkObjectKey[] queries)
        {
            var matches = new LocationColumns.Match[columns.Capacity(queries.Length)];
            int count = columns.Locate(queries, matches, plan);
            int next = 0;
            for (int q = 0; q < queries.Length; ++q)
            {
                if (!byKey.TryGetValue(queries[q], out var expected)) continue;
                foreach (var location in expected)
                {
                    if (next >= count || matches[next].Query != q ||
                        columns.Direct(matches[next].Row, queries[q]) != location)
                        throw new InvalidDataException("Missing or reordered match.");
                    ++next;
                }
            }
            if (next != count) throw new InvalidDataException("Unexpected match.");
            ++checks;
        }
    }

    private static ChunkObjectKey Key(int id) => new(HashSuiteIds.Sha256V1, new(Digest(id)));

    private static Hash256 Digest(int value)
    {
        Span<byte> id = stackalloc byte[32];
        id.Clear();
        BinaryPrimitives.WriteInt32BigEndian(id[28..], value);
        return Hash256.FromBytes(id);
    }
}
