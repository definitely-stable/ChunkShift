using System.Diagnostics;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.PackLab;

// #145 E3 follow-up. One cell starts empty and survives four related batches.
// Repeat the entire cell in four counterbalanced blocks, never sharing indexes.
internal static class CacheStudy
{
    private sealed record Cell(string Policy, long Limit)
    {
        public double[][] TimesUs { get; } = new double[4][];
        public BoundedIndexCache.State[] States { get; } =
            Policy == "direct" ? [] : new BoundedIndexCache.State[4];
    }

    private static Cell[] Cases() =>
    [
        new("direct", 0), new("lru", 0),
        new("lru", 64 << 10), new("resident", 64 << 10),
        new("lru", 256 << 10), new("resident", 256 << 10),
        new("lru", 1 << 20), new("resident", 1 << 20),
        new("lru", 4 << 20)
    ];

    internal static async Task<object> RunAsync(string name, V1Scale spec, PackRebuild source, int[] starts,
        string[] paths, LocationColumns columns)
    {
        if (name is not ("mixed" or "blake" or "ceiling"))
            throw new ArgumentException("Unsupported cache trace.", nameof(name));
        await CheckBoundsAsync(columns.Table, paths);
        int narrow = name == "ceiling" ? 572 : 0;
        int wide = name == "ceiling" ? 544 : 0;
        var traces = new Dictionary<string, object>();
        foreach (string trace in new[] { "repeat", "slide", "wide" })
        {
            int width = trace == "wide" ? Math.Min(64, spec.Packs) : 8;
            var probes = new LocationProbe[4];
            for (int step = 0; step < probes.Length; ++step)
            {
                int first = trace == "wide" ? wide : narrow + (trace == "slide" ? step % 3 * 2 : 0);
                var keys = V1Locations.Batch(source, starts[first..(first + width)], spec, 1000);
                probes[step] = new LocationProbe(columns, paths, keys, mergeOnly: true);
            }
            traces.Add(trace, await MeasureAsync(probes, columns.Table, paths));
        }
        return new
        {
            runtime = Environment.Version.ToString(), observed = V1Scale.Projection(source),
            columns.Sizes, boundsChecked = true, traces
        };
    }

    private static async Task<object> MeasureAsync(LocationProbe[] probes, PackDescriptor[] table, string[] paths)
    {
        var cells = Cases();
        var answers = new LocationProbe.Answer[probes.Length];
        int[] pending = new int[table.Length];
        for (int block = -1; block < 4; ++block)
        {
            // Warmup and the first block start with A. Reverse each pair of
            // blocks and rotate the second pair to move A into the middle.
            for (int i = 0; i < cells.Length; ++i)
            {
                int position = block is 1 or 3 ? cells.Length - i - 1 : i;
                var cell = cells[(position + (block >= 2 ? 4 : 0)) % cells.Length];
                using var cache = cell.Policy == "direct" ? null : new BoundedIndexCache(table, paths, cell.Limit);
                var samples = new double[probes.Length];
                for (int step = 0; step < probes.Length; ++step)
                {
                    var probe = probes[step];
                    probe.Reset();
                    long start = Stopwatch.GetTimestamp();
                    if (cache == null) probe.Direct();
                    else await probe.ResolveAsync(cache, cell.Policy == "resident", pending);
                    samples[step] = Stopwatch.GetElapsedTime(start).TotalMicroseconds;

                    var answer = probe.Project();
                    if (block == -1 && cache == null) answers[step] = answer;
                    if (answers[step] != answer) throw new InvalidDataException("Repeated answer changed.");
                    if (cache == null) continue;
                    var state = cache.Snapshot();
                    if (block == -1) cell.States[step] = state;
                    if (state != cell.States[step]) throw new InvalidDataException("Cache trace changed.");
                }
                if (block >= 0) cell.TimesUs[block] = samples;
            }
        }
        return new { answers, cells };
    }

    private static async Task CheckBoundsAsync(PackDescriptor[] table, string[] paths)
    {
        int min = table.Min(p => p.FrameCount), max = table.Max(p => p.FrameCount);
        int small = Array.FindIndex(table, d => d.FrameCount == min);
        int large = Array.FindIndex(table, d => d.FrameCount == max);
        long bytes = BoundedIndexCache.Charge(table[small]);
        static void Use(PackIndex index) => _ = index.At(0);

        using (var below = new BoundedIndexCache(table, paths, bytes - 1))
        {
            await below.VisitAsync(small, Use);
            await below.VisitAsync(small, Use);
            if (below.Snapshot() is not { Opens: 2, Bypasses: 2, Peak: 0, PeakSources: 1 })
                throw new InvalidDataException("Oversized metadata was retained.");
        }
        using var exact = new BoundedIndexCache(table, paths, bytes);
        await exact.VisitAsync(small, Use);
        if (small != large) await exact.VisitAsync(large, Use);
        await exact.VisitAsync(small, Use);
        var state = exact.Snapshot();
        if (state.Hits != 1 || state.Bypasses != (small == large ? 0 : 1) ||
            state.Resident != bytes || state.Evictions != 0 || state.Peak != bytes)
            throw new InvalidDataException("Incorrect exact-fit admission or bypass.");
        exact.Dispose();
        if (exact.Snapshot().Resident != 0) throw new InvalidDataException("Leaked cache entry.");
    }
}
