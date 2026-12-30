using System.Diagnostics;
using System.Globalization;
using System.Runtime.CompilerServices;
using System.Security.Cryptography;
using ChunkShift.Repository.Packs;
using static System.Buffers.Binary.BinaryPrimitives;

namespace ChunkShift.Repository.PackLab;

// REPO-INDEX-005, run 005. Keep the fused resolver as a control for the
// per-pack diagnostic split. Scratch is shared by all cases of one size.
internal static class StageStudy
{
    private enum Mode { Direct, Fused, Staged }

    private readonly record struct Sample(long Total, long Search, long Group, long Resolve, long Gather, long Scatter);
    private sealed record Work(string Name, ChunkObjectKey[] Keys, int Packs);
    private sealed record Result(LocationProbe.Answer Answer, int[] Counts)
    {
        internal readonly Sample[][] Times = [new Sample[6], new Sample[6], new Sample[6]];

        internal object Export()
        {
            var bytes = new byte[Counts.Length * sizeof(int)];
            for (int i = 0; i < Counts.Length; ++i) WriteInt32LittleEndian(bytes.AsSpan(4 * i), Counts[i]);
            return new
            {
                Answer, countsSha256 = Convert.ToHexStringLower(SHA256.HashData(bytes)),
                minRows = Counts.Where(n => n > 0).Min(), maxRows = Counts.Max(),
                direct = Times[0], fused = Times[1], staged = Times[2]
            };
        }
    }

    internal static async Task<object> RunAsync(string name, V1Scale spec, PackRebuild source, int[] starts,
        string[] paths, LocationColumns columns)
    {
        if (name is not ("ceiling" or "mixed") || spec.Copies != (columns.Copies > 0))
            throw new InvalidDataException("Unexpected stage profile.");
        const int budget = 64 << 20;
        using var cache = new BoundedIndexCache(columns.Table, paths, budget);
        for (int p = 0; p < paths.Length; ++p) await cache.VisitAsync(p, static _ => { });
        var initial = cache.Snapshot();
        if (initial.Opens != paths.Length || initial.Evictions != 0 || initial.Bypasses != 0)
            throw new InvalidDataException("Incomplete cache priming.");

        int capacity = columns.Table.Max(p => p.FrameCount);
        var buffer = new LocationProbe.StageBuffer(capacity);
        int[] order = Enumerable.Range(0, paths.Length).ToArray();
        int visits = 0;
        var orders = ThresholdStudy.Orders;
        var cases = new Dictionary<string, object>();
        foreach (var (count, start, end, origin) in FanoutStudy.Windows)
        {
            var batch = new ChunkObjectKey[count];
            var probe = new LocationProbe(columns, paths, batch, BatchPlan.Gap32);
            var requests = Requests(source, spec, starts, count, start, end, origin);
            var results = new Dictionary<string, Result>();
            for (int block = -1; block < orders.Length; ++block)
            {
                for (int j = 0; j < requests.Length; ++j)
                {
                    int i = block > 0 && block % 2 == 1 ? requests.Length - 1 - j : j;
                    var work = requests[i];
                    work.Keys.CopyTo(batch, 0);
                    foreach (int side in orders[Math.Max(block, 0)])
                    {
                        var mode = (Mode)side;
                        var sample = await MeasureAsync(probe, mode, cache, buffer);
                        var answer = probe.Project();
                        if (!results.TryGetValue(work.Name, out var result))
                        {
                            if (block != -1 || mode != Mode.Direct || answer.Packs != work.Packs ||
                                answer.Hits != count - count / 4 || answer.Locations < answer.Hits ||
                                (answer.Locations > answer.Hits) != spec.Copies)
                                throw new InvalidDataException("Invalid control or batch footprint.");
                            results.Add(work.Name, result = new(answer, new int[paths.Length]));
                        }
                        if (answer != result.Answer) throw new InvalidDataException("Changed answer.");
                        if (block >= 0) result.Times[side][block] = sample;
                        if (mode == Mode.Direct) continue;
                        if (mode == Mode.Staged && (buffer.Groups != answer.Packs || buffer.Rows != answer.Locations))
                            throw new InvalidDataException("Incomplete staged output.");
                        CheckGroups(probe, result, block < 0 && mode == Mode.Fused);
                        visits += answer.Packs;
                        var counts = result.Counts;
                        order = order.Where(p => counts[p] == 0)
                            .Concat(Enumerable.Range(0, counts.Length).Where(p => counts[p] != 0)).ToArray();
                        if (cache.Snapshot() != (initial with { Hits = visits, OldestFirst = string.Join(',', order) }))
                            throw new InvalidDataException("Incorrect cache charge, visits or LRU order.");
                    }
                }
            }
            cases.Add(count.ToString(CultureInfo.InvariantCulture),
                results.ToDictionary(pair => pair.Key, pair => pair.Value.Export()));
        }
        return new
        {
            runtime = Environment.Version.ToString(), observed = V1Scale.Projection(source),
            columns.Sizes, budget, initial, final = cache.Snapshot(), orders, cases,
            frequency = Stopwatch.Frequency, capacity, rowBytes = Unsafe.SizeOf<RebuiltLocation>()
        };
    }

    private static void CheckGroups(LocationProbe probe, Result result, bool first)
    {
        int begin = 0, touched = 0;
        var ends = probe.GroupEnds;
        for (int p = 0; p < ends.Length; ++p)
        {
            int n = ends[p] - begin;
            if (first) result.Counts[p] = n;
            if (n < 0 || result.Counts[p] != n) throw new InvalidDataException("Changed pack group.");
            if (n != 0) ++touched;
            begin = ends[p];
        }
        if (begin != result.Answer.Locations || touched != result.Answer.Packs)
            throw new InvalidDataException("Group totals disagree.");
    }

    private static async ValueTask<Sample> MeasureAsync(LocationProbe probe, Mode mode, BoundedIndexCache cache,
        LocationProbe.StageBuffer buffer)
    {
        probe.Reset();
        var stages = mode == Mode.Staged ? buffer : null;
        stages?.Reset();
        long start = Stopwatch.GetTimestamp();
        probe.Search();
        long found = Stopwatch.GetTimestamp();
        long grouped = found;
        if (mode == Mode.Direct) probe.DirectMatches();
        else
        {
            if (probe.Group()) throw new InvalidDataException("Expected counting sort.");
            grouped = Stopwatch.GetTimestamp();
            await probe.ResolveGroupsAsync(cache, false, [], false, stages);
        }
        long finish = Stopwatch.GetTimestamp();
        return new(finish - start, found - start, grouped - found, finish - grouped,
            stages?.GatherTicks ?? 0, stages?.ScatterTicks ?? 0);
    }

    private static Work[] Requests(PackRebuild source, V1Scale spec, int[] starts,
        int count, int first, int end, int origin)
    {
        if (spec.Copies)
        {
            // Complete adjacent Raw/zstd pack pairs. Each window must
            // contain enough distinct IDs before the misses are introduced.
            int[] widths = count == 32_000 ? [128, 96, 80] : [128, 112];
            return widths.Select(width => new Work($"p{width}",
                V1Locations.Batch(source, starts[..width], spec, count), width)).ToArray();
        }

        var original = FanoutStudy.Select(source, spec, starts, count, first, end, origin);
        var cases = new List<Work>();
        for (int i = 0; i < original.Length; ++i)
            cases.Add(new(FanoutStudy.Shapes[i], V1Locations.Prepare(original[i], 4), spec.Packs));

        // At full width this is exactly the original spread selection.
        int cycle = spec.Locations / spec.Packs;
        foreach (int width in new[] { 512, 256, 128, 64 })
        {
            var keys = new ChunkObjectKey[count];
            for (int i = 0; i < count; ++i)
            {
                int p = (origin + 405 * (i % width)) % spec.Packs;
                int ordinal = (first + i / width) % cycle;
                keys[i] = source.Locations[starts[p] + ordinal].Frame.Key;
            }
            cases.Add(new($"p{width}", V1Locations.Prepare(keys, 4), width));
        }
        return cases.ToArray();
    }
}
