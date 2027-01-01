using System.Diagnostics;
using System.Globalization;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.PackLab;

// REPO-INDEX-005, run 004. Dense batches with disjoint physical windows.
internal static class FanoutStudy
{
    private static readonly BatchPlan[] Plans = [BatchPlan.Gap32, BatchPlan.LowerBound, BatchPlan.Fanout8];
    internal static readonly (int Count, int Start, int End, int Origin)[] Windows =
        [(32_000, 544, 736, 137), (48_000, 736, 976, 701)];
    internal static readonly string[] Shapes = ["head", "middle", "high", "edges", "eight", "stripes", "islands", "spread"];

    internal static async Task<object> RunAsync(string name, V1Scale spec, PackRebuild source, int[] starts,
        string[] paths, LocationColumns columns)
    {
        if (name != "ceiling" || columns.Copies != 0) throw new InvalidDataException("Expected ceiling.");
        int checks = Plans.Sum(BatchChecks.Validate);
        int edgeChecks = BatchChecks.ValidatePrefixes(Plans);
        var directory = MeasureDirectory(columns);
        const int budget = 64 << 20;
        using var cache = new BoundedIndexCache(columns.Table, paths, budget);
        for (int p = 0; p < paths.Length; ++p) await cache.VisitAsync(p, static _ => { });
        var initial = cache.Snapshot();
        if (initial.Opens != paths.Length || initial.Evictions != 0 || initial.Bypasses != 0)
            throw new InvalidDataException("Incomplete cache priming.");

        var orders = ThresholdStudy.Orders;
        var cases = Shapes.ToDictionary(shape => shape, _ => new Dictionary<string, object>());
        foreach (var (count, start, end, origin) in Windows)
        {
            if (columns.IsSparse(count)) throw new InvalidDataException("Expected dense queries.");
            var batches = Select(source, spec, starts, count, start, end, origin);
            bool directFirst = count == 32_000;
            for (int i = 0; i < Shapes.Length; ++i)
            {
                int shape = directFirst ? i : Shapes.Length - i - 1;
                var keys = V1Locations.Prepare(batches[shape], 4);
                var probes = Plans.Select(plan => new LocationProbe(columns, paths, keys, plan)).ToArray();
                probes[0].Direct();
                var answer = probes[0].Project();
                if (answer.Locations != count - count / 4 || LocationProbe.UsePairs(answer.Locations, paths.Length))
                    throw new InvalidDataException("Unexpected hit count or grouping.");

                var directSearch = Plans.Select(_ => new double[orders.Length]).ToArray();
                var warmSearch = Plans.Select(_ => new double[orders.Length]).ToArray();
                var first = await ThresholdStudy.MeasureAsync(probes, orders, answer, directFirst ? null : cache,
                    directFirst ? directSearch : warmSearch);
                var second = await ThresholdStudy.MeasureAsync(probes, orders, answer, directFirst ? cache : null,
                    directFirst ? warmSearch : directSearch);
                cases[Shapes[shape]].Add(count.ToString(CultureInfo.InvariantCulture), new
                {
                    answer, directFirst, direct = directFirst ? first : second, warm = directFirst ? second : first,
                    directSearch, warmSearch
                });
            }
        }
        return new
        {
            runtime = Environment.Version.ToString(), observed = V1Scale.Projection(source),
            columns.Sizes, checks, edgeChecks, directory, budget, initial, final = cache.Snapshot(),
            plans = Plans.Select(p => p.ToString()), orders, cases
        };
    }

    private static object MeasureDirectory(LocationColumns columns)
    {
        columns.BuildFanout();
        var buildUs = new double[6];
        var allocated = new long[buildUs.Length];
        for (int i = 0; i < buildUs.Length; ++i)
        {
            long before = GC.GetAllocatedBytesForCurrentThread();
            long start = Stopwatch.GetTimestamp();
            columns.BuildFanout();
            buildUs[i] = Stopwatch.GetElapsedTime(start).TotalMicroseconds;
            allocated[i] = GC.GetAllocatedBytesForCurrentThread() - before;
        }
        return new
        {
            ends = columns.PrefixEnds.ToArray(), bytes = columns.PrefixEnds.Length * sizeof(int), buildUs, allocated
        };
    }

    internal static ChunkObjectKey[][] Select(PackRebuild source, V1Scale spec, int[] starts, int count,
        int first, int end, int origin)
    {
        if (end > spec.Locations / spec.Packs) throw new InvalidDataException("Window exceeds shortest pack.");
        var keys = Shapes.Select(_ => new ChunkObjectKey[count]).ToArray();
        int[] sizes = new int[keys.Length];
        Span<byte> id = stackalloc byte[32];
        for (int ordinal = first; ordinal < end; ++ordinal)
        {
            for (int step = 0; step < spec.Packs; ++step)
            {
                int p = (origin + 405 * step) % spec.Packs;
                var key = source.Locations[starts[p] + ordinal].Frame.Key;
                key.ChunkId.Value.CopyTo(id);
                int b = id[0];
                if (b < 64) Add(0, key);
                if (b is >= 96 and < 160) Add(1, key);
                if (b >= 192) Add(2, key);
                if (b is < 32 or >= 224) Add(3, key);
                if ((b & 31) is >= 12 and < 20) Add(4, key);
                if ((b & 7) is >= 3 and < 5) Add(5, key);
                if (id[1] is >= 96 and < 160) Add(6, key);
                Add(7, key);
            }
            if (sizes.All(n => n == count)) return keys;
        }
        throw new InvalidDataException("Insufficient candidate keys.");

        void Add(int i, ChunkObjectKey key)
        {
            if (sizes[i] < count) keys[i][sizes[i]++] = key;
        }
    }
}
