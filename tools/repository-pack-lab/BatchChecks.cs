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
    internal static async Task ValidateGroupingAsync(PackRebuild source, LocationColumns columns, string[] paths,
        GroupLayout layout = GroupLayout.Positions)
    {
        ChunkObjectKey[] keys = [source.Locations[1].Frame.Key, source.Locations[2].Frame.Key,
            source.Locations[columns.Table[0].FrameCount + 1].Frame.Key];
        Array.Sort(keys, static (a, b) => LocationColumns.Compare(a.ChunkId.Value, b.ChunkId.Value));
        var probe = new LocationProbe(columns, paths, keys, BatchPlan.Sparse32, layout);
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

    // In the mixed corpus both encodings of a key share the same ordinal.
    // Also build two small real packs where a copy moves from ordinal 0 to 2.
    internal static async Task ValidateFrameTargetsAsync(PackRebuild source, LocationColumns columns, string[] paths,
        GroupLayout layout)
    {
        if (columns.Copies != 0)
        {
            await CheckAsync(columns, paths, source.Locations[0].Frame.Key, source.Locations[1].Frame.Key,
                sparse: true);
        }
        var dir = Directory.CreateTempSubdirectory("chunkshift-ordinals-");
        try
        {
            string[] files = [Path.Combine(dir.FullName, "a.pack"), Path.Combine(dir.FullName, "b.pack")];
            byte[][] payloads = [[1], [2], [3], [4]];
            var keys = payloads.Select(raw => new ChunkObjectKey(HashSuiteIds.Sha256V1,
                new(Hash256.FromBytes(System.Security.Cryptography.SHA256.HashData(raw))))).ToArray();
            int[][] contents = [[0, 1], [2, 3, 0]];
            var limits = new PackLimits();
            for (int p = 0; p < files.Length; ++p)
            {
                using var file = File.Create(files[p]);
                using var writer = PackWriter.ForFixture(file, HashSuiteIds.Sha256V1, limits, 4096, new(Digest(p + 1)));
                foreach (int i in contents[p])
                    await writer.AppendAsync(PackInput.Raw(payloads[i], keys[i], limits));
                await writer.CompleteAsync();
            }
            var rebuilt = await PackRebuilder.RebuildAsync(files, limits, new());
            var fixture = new LocationColumns(rebuilt);
            fixture.Validate(rebuilt);
            await CheckAsync(fixture, files, keys[0], keys[1], sparse: false);
        }
        finally
        {
            dir.Delete(recursive: true);
        }

        async Task CheckAsync(LocationColumns data, string[] files, ChunkObjectKey shared,
            ChunkObjectKey single, bool sparse)
        {
            ChunkObjectKey[] keys = [Key(0), shared, single];
            Array.Sort(keys, static (a, b) => LocationColumns.Compare(a.ChunkId.Value, b.ChunkId.Value));
            var probe = new LocationProbe(data, files, keys, BatchPlan.Gap32, layout);
            probe.Direct();
            var expected = probe.Project();
            using var cache = new BoundedIndexCache(data.Table, files, 4 << 20);
            probe.Reset();
            probe.Search();
            if (expected is not { Hits: 2, Locations: 3, Packs: 2 } || probe.Group() != sparse)
                throw new InvalidDataException("Incorrect alternate location groups.");
            await probe.ResolveGroupsAsync(cache, false, [], sparse);
            if (probe.Project() != expected)
                throw new InvalidDataException("Lost or reordered alternate location.");
        }
    }

    internal static async Task ValidateCompactAsync(PackRebuild source, LocationColumns columns, string[] paths,
        V1Scale spec, int[] starts)
    {
        const int limit = ushort.MaxValue + 1;
        PackDescriptor edge = columns.Table[0] with { FrameCount = limit };
        if (!LocationProbe.FitsCompact(limit, [edge]) || LocationProbe.FitsCompact(limit + 1, [edge]) ||
            LocationProbe.FitsCompact(1, [edge, edge with { FrameCount = limit + 1 }]))
            throw new InvalidDataException("Incorrect compact capacity boundary.");
        foreach (int ordinal in new[] { 0, 1, 32767, 32768, 65535 })
        foreach (int position in new[] { 0, 1, 32767, 32768, 65535 })
            if (LocationProbe.DecodeTarget(LocationProbe.EncodeTarget(ordinal, position)) != (ordinal, position))
                throw new InvalidDataException("Compact target failed to round-trip.");
        foreach (var (ordinal, position) in new[] { (-1, 0), (0, -1), (limit, 0), (0, limit) })
        {
            try
            {
                _ = LocationProbe.EncodeTarget(ordinal, position);
                throw new InvalidDataException("Compact target truncated an index.");
            }
            catch (OverflowException) { }
        }

        // Real sorted, all-hit batches exercise the last compact position
        // and the first out-of-domain position, with identical answer checks.
        if (spec.Copies) return;
        using var cache = new BoundedIndexCache(columns.Table, paths, 64 << 20);
        foreach (int count in new[] { limit, limit + 1 })
        {
            var keys = V1Locations.Batch(source, starts, spec, count, flipEvery: 0);
            var probe = new LocationProbe(columns, paths, keys, BatchPlan.Gap32, GroupLayout.Frame16);
            probe.Direct();
            var expected = probe.Project();
            probe.Reset();
            await probe.ResolveAsync(cache, false, []);
            if (expected.Locations != count || probe.Compact != (count == limit) || probe.Project() != expected)
                throw new InvalidDataException("Compact position boundary or fallback mismatch.");
        }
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
        if (plan == BatchPlan.Fanout8) columns.BuildFanout();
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

    // Walk every prefix, including empty ranges, with repeated parents
    // at both ends of the table. The expected rows come from the flat map.
    internal static int ValidatePrefixes(BatchPlan[] plans)
    {
        int[] prefixes = [0, 3, 127, 128, 254, 255];
        var packs = new List<PackDescriptor>();
        var rows = new List<RebuiltLocation>();
        for (int p = 0; p < 3; ++p)
        {
            var id = new PackId(Digest(p));
            int ordinal = 0;
            foreach (int b in prefixes)
            {
                foreach (int last in new[] { 1, 254 })
                {
                    if (p != 0 && last == 1) continue;
                    rows.Add(new(id, new(PrefixKey(b, last), ordinal, 64L + ordinal, 1, 1, 0, PackEncoding.Raw)));
                    ++ordinal;
                }
            }
            packs.Add(new(id, default, HashSuiteIds.Sha256V1, 168 + 61L * ordinal, ordinal));
        }

        var source = new PackRebuild(packs, rows, packs.Sum(p => p.PhysicalBytes), 60L * rows.Count, rows.Count);
        var columns = new LocationColumns(source);
        columns.Validate(source);
        columns.BuildFanout();
        for (int b = 0; b < 256; ++b)
            if (columns.PrefixEnds[b] != 2 * prefixes.Count(p => p <= b))
                throw new InvalidDataException("Incorrect cumulative row count.");

        ChunkObjectKey[][] batches =
        [
            [.. Enumerable.Range(0, 256).SelectMany(b =>
                new[] { PrefixKey(b, 0), PrefixKey(b, 1), PrefixKey(b, 254), PrefixKey(b, 255) })],
            [PrefixKey(1, 0), PrefixKey(2, 255), PrefixKey(129, 1), PrefixKey(253, 254)],
            [PrefixKey(3, 255), PrefixKey(126, 255), PrefixKey(127, 1), PrefixKey(128, 254), PrefixKey(255, 254)],
            [new(HashSuiteIds.Blake3256V1, PrefixKey(0, 1).ChunkId), PrefixKey(254, 254), PrefixKey(255, 255)],
            [PrefixKey(255, 254), PrefixKey(255, 255)]
        ];
        foreach (var plan in plans)
        {
            foreach (var queries in batches)
            {
                var actual = new LocationColumns.Match[columns.Capacity(queries.Length)];
                int count = columns.Locate(queries, actual, plan), next = 0;
                for (int q = 0; q < queries.Length; ++q)
                {
                    foreach (var row in rows)
                    {
                        if (row.Frame.Key != queries[q]) continue;
                        if (next >= count || actual[next].Query != q ||
                            columns.Direct(actual[next++].Row, queries[q]) != row)
                            throw new InvalidDataException("Lost or reordered prefix result.");
                    }
                }
                if (next != count) throw new InvalidDataException("Unexpected prefix result.");
            }
        }
        return batches.Length * plans.Length;

        static ChunkObjectKey PrefixKey(int prefix, int last)
        {
            Span<byte> id = stackalloc byte[32];
            id.Clear();
            id[0] = (byte)prefix;
            id[^1] = (byte)last;
            return new(HashSuiteIds.Sha256V1, new(Hash256.FromBytes(id)));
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
