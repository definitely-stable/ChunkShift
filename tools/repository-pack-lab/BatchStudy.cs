using System.Diagnostics;
using System.Globalization;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.PackLab;

// Measure the change within each addressing mode. Timing stops before
// projecting an answer or comparing cache state. Reset before every call.
internal static class BatchStudy
{
    internal static async Task<object> RunAsync(string name, V1Scale spec, PackRebuild source, int[] starts,
        string[] paths, LocationColumns columns)
    {
        if (name is not ("mixed" or "blake" or "ceiling"))
            throw new ArgumentException("Unsupported batch profile.", nameof(name));
        int checks = BatchChecks.Validate();
        await BatchChecks.ValidateGroupingAsync(source, columns, paths);
        int start = name == "ceiling" ? 544 : 0;
        var window = starts[start..(start + Math.Min(64, spec.Packs))];
        var cases = new Dictionary<string, object>();
        foreach (int count in new[] { 1, 2, 8, 32, 128, 1000, 10_000 })
        {
            if (count > spec.Locations) break;
            await AddAsync(count.ToString(CultureInfo.InvariantCulture), count, 4);
        }
        await AddAsync("hit128", 128, 0);
        await AddAsync("miss128", 128, 1);
        return new
        {
            runtime = Environment.Version.ToString(), observed = V1Scale.Projection(source),
            columns.Sizes, checks, cases
        };

        async Task AddAsync(string label, int count, int flipEvery)
        {
            var keys = V1Locations.Batch(source, window, spec, count, flipEvery);
            var original = new LocationProbe(columns, paths, keys, BatchPlan.Merge);
            var candidate = new LocationProbe(columns, paths, keys, BatchPlan.Sparse32);
            original.Direct();
            var answer = original.Project();
            var modes = new Dictionary<string, object>();
            foreach (string mode in new[] { "direct", "warm", "empty" })
            {
                if (mode == "empty" && count is not (32 or 1000)) continue;
                modes.Add(mode, await CompareAsync(original, candidate, answer, columns.Table, paths, mode));
            }
            cases.Add(label, new
            {
                answer, modes, sparse = columns.IsSparse(count), capacity = columns.Capacity(count),
                sparseGrouping = LocationProbe.UsePairs(answer.Locations, paths.Length)
            });
        }
    }

    private static async Task<object> CompareAsync(LocationProbe original, LocationProbe candidate,
        LocationProbe.Answer answer, PackDescriptor[] table, string[] paths, string mode)
    {
        int[] pending = []; // Both controls use ascending pack order.
        using var warm = mode == "warm" ? new BoundedIndexCache(table, paths, 4 << 20) : null;
        BoundedIndexCache.State? signature = null;
        if (warm != null)
        {
            original.Reset();
            await original.ResolveAsync(warm, false, pending);
            signature = warm.Snapshot();
            if (original.Project() != answer || signature.Value.Resident != answer.CacheBytes ||
                signature.Value.Opens != answer.Packs)
                throw new InvalidDataException("Incomplete cache priming.");
        }

        int repeats = mode == "empty" ? 1 : 4;
        var mergeUs = new double[4][];
        var adaptiveUs = new double[4][];
        int accesses = 0;
        for (int block = -1; block < 4; ++block)
        {
            bool mergeFirst = block is -1 or 0 or 3;
            for (int side = 0; side < 2; ++side)
            {
                bool control = mergeFirst == (side == 0);
                var probe = control ? original : candidate;
                var samples = new double[block < 0 ? 1 : repeats];
                for (int pass = 0; pass < samples.Length; ++pass)
                {
                    using var empty = mode == "empty" ? new BoundedIndexCache(table, paths, 4 << 20) : null;
                    var cache = warm ?? empty;
                    probe.Reset();
                    long start = Stopwatch.GetTimestamp();
                    if (cache == null) probe.Direct();
                    else await probe.ResolveAsync(cache, false, pending);
                    samples[pass] = Stopwatch.GetElapsedTime(start).TotalMicroseconds;

                    if (probe.Project() != answer) throw new InvalidDataException("Batch results diverged.");
                    if (cache == null) continue;
                    var state = cache.Snapshot();
                    signature ??= state;
                    if (warm != null) accesses += answer.Packs;
                    if (state != (signature.Value with { Hits = accesses }))
                        throw new InvalidDataException("Batch changed cache behavior.");
                }
                if (block >= 0) (control ? mergeUs : adaptiveUs)[block] = samples;
            }
        }
        return new { mergeUs, adaptiveUs, initialFill = signature };
    }
}
