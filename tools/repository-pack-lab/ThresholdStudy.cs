using System.Diagnostics;
using System.Globalization;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.PackLab;

// REPO-INDEX-005, runs 002 and 003. Force each search on both sides of the
// historical threshold, without changing the earlier controls.
internal static class ThresholdStudy
{
    private static readonly int[] Counts = [10_000, 16_000, 24_000, 31_250, 31_251, 40_000, 48_000, 64_000];
    private static readonly BatchPlan[] Plans = [BatchPlan.Merge, BatchPlan.Gallop, BatchPlan.Gallop8];
    internal static readonly int[][] Orders = [[0, 1, 2], [2, 1, 0], [1, 2, 0], [0, 2, 1], [2, 0, 1], [1, 0, 2]];

    internal static async Task<object> RunAsync(string name, V1Scale spec, PackRebuild source, int[] starts,
        string[] paths, LocationColumns columns, bool gaps)
    {
        if (name != "ceiling" || columns.Copies != 0) throw new InvalidDataException("Expected ceiling.");
        BatchPlan[] plans = gaps ? [BatchPlan.Sparse32, BatchPlan.Gap32] : Plans;
        int[][] orders = gaps ? [[0, 1], [1, 0], [1, 0], [0, 1], [0, 1], [1, 0]] : Orders;
        int[] counts = gaps ? [31_251, 40_000, 64_000] : Counts;
        int checks = plans.Sum(BatchChecks.Validate);
        if (!gaps) checks += BatchChecks.Validate();
        var candidates = Select(source, spec, starts);
        const int budget = 64 << 20;
        using var cache = new BoundedIndexCache(columns.Table, paths, budget);
        for (int p = 0; p < paths.Length; ++p) await cache.VisitAsync(p, static _ => { });
        var initial = cache.Snapshot();
        if (initial.Opens != paths.Length || initial.Evictions != 0 || initial.Bypasses != 0)
            throw new InvalidDataException("Incomplete cache priming.");

        var cases = new Dictionary<string, object>();
        foreach (var (shape, keys) in candidates)
        {
            var results = new Dictionary<string, object>();
            foreach (int count in counts)
            {
                var batch = V1Locations.Prepare(keys.GetRange(0, count).ToArray(), 4);
                var probes = plans.Select(plan => new LocationProbe(columns, paths, batch, plan)).ToArray();
                probes[0].Direct();
                var answer = probes[0].Project();
                if (answer.Locations != count - count / 4 || LocationProbe.UsePairs(answer.Locations, paths.Length))
                    throw new InvalidDataException("Unexpected hit count or grouping.");
                var direct = await MeasureAsync(probes, orders, answer, null);
                var warm = await MeasureAsync(probes, orders, answer, cache);
                results.Add(count.ToString(CultureInfo.InvariantCulture), new
                {
                    answer, sparse32 = columns.IsSparse(count), direct, warm
                });
            }
            cases.Add(shape, results);
        }
        return new
        {
            runtime = Environment.Version.ToString(), observed = V1Scale.Projection(source),
            columns.Sizes, checks, budget, initial, final = cache.Snapshot(), orders, cases
        };
    }

    private static Dictionary<string, List<ChunkObjectKey>> Select(PackRebuild source, V1Scale spec, int[] starts)
    {
        int max = Counts[^1];
        var spread = new List<ChunkObjectKey>(max);
        var tail = new List<ChunkObjectKey>(max);
        var bands = new List<ChunkObjectKey>(max);
        Span<byte> id = stackalloc byte[32];
        int perPack = spec.Locations / spec.Packs;
        for (int frame = 0; frame <= perPack; ++frame)
        {
            for (int p = 0; p < starts.Length; ++p)
            {
                if (frame == perPack && p >= spec.Locations % spec.Packs) break;
                var key = source.Locations[starts[p] + frame].Frame.Key;
                key.ChunkId.Value.CopyTo(id);
                if (spread.Count < max) spread.Add(key);
                if (tail.Count < max && id[0] >= 224) tail.Add(key);
                if (bands.Count < max && (id[0] & 7) == 0) bands.Add(key);
                if (spread.Count == max && tail.Count == max && bands.Count == max)
                    return new() { ["spread"] = spread, ["tail"] = tail, ["bands"] = bands };
            }
        }
        throw new InvalidDataException("Insufficient candidate keys.");
    }

    internal static async Task<double[][]> MeasureAsync(LocationProbe[] probes, int[][] orders,
        LocationProbe.Answer answer, BoundedIndexCache? cache, double[][]? searchUs = null)
    {
        var times = probes.Select(_ => new double[orders.Length]).ToArray();
        var before = cache?.Snapshot();
        string? order = null;
        int visits = 0;
        for (int block = -1; block < orders.Length; ++block)
        {
            foreach (int i in orders[Math.Max(block, 0)])
            {
                var probe = probes[i];
                probe.Reset();
                long start = Stopwatch.GetTimestamp();
                probe.Search();
                long split = searchUs == null ? 0 : Stopwatch.GetTimestamp();
                if (cache == null) probe.DirectMatches();
                else await probe.ResolveMatchesAsync(cache, false, []);
                long finish = Stopwatch.GetTimestamp();
                if (block >= 0)
                {
                    times[i][block] = Stopwatch.GetElapsedTime(start, finish).TotalMicroseconds;
                    if (searchUs != null)
                        searchUs[i][block] = Stopwatch.GetElapsedTime(start, split).TotalMicroseconds;
                }
                if (probe.Project() != answer) throw new InvalidDataException("Incorrect batch projection.");
                if (before is not { } initial || cache == null) continue;
                visits += answer.Packs;
                var state = cache.Snapshot();
                order ??= state.OldestFirst;
                if (state != (initial with { Hits = initial.Hits + visits, OldestFirst = order }))
                    throw new InvalidDataException("Incorrect cache visits or order.");
            }
        }
        return times;
    }
}
