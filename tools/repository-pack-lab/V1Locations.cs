using System.Diagnostics;
using ChunkShift.Primitives;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.PackLab;

internal static class V1Locations
{
    internal static async Task<object> RunAsync(string command, string name, string directory)
    {
        var spec = V1Scale.Profile(name);
        string[] paths = spec.Paths(directory);
        var files = Enumerable.Range(0, paths.Length).ToDictionary(i => V1Scale.Id(name, i));
        new Random(144).Shuffle(paths);
        var source = await PackRebuilder.RebuildAsync(paths, new(), new());
        if (source.Packs.Count != spec.Packs || source.Locations.Count != spec.Locations)
            throw new InvalidDataException("Unexpected source geometry.");

        paths = spec.Paths(directory);
        var numbered = new int[spec.Packs];
        var byOrdinal = new string[spec.Packs];
        int at = 0;
        for (int i = 0; i < source.Packs.Count; ++i)
        {
            var pack = source.Packs[i];
            int p = files[pack.PackId];
            if (pack.HashSuite != spec.Suite ||
                pack.FrameCount != spec.Locations / spec.Packs + (p < spec.Locations % spec.Packs ? 1 : 0))
                throw new InvalidDataException("Unexpected fixture partition.");
            numbered[p] = at;
            byOrdinal[i] = paths[p];
            at += pack.FrameCount;
        }

        long allocated = GC.GetTotalAllocatedBytes(precise: true);
        long start = Stopwatch.GetTimestamp();
        var columns = new LocationColumns(source);
        double buildMs = Stopwatch.GetElapsedTime(start).TotalMilliseconds;
        allocated = GC.GetTotalAllocatedBytes(precise: true) - allocated;
        columns.Validate(source);
        if (command == "v1-layouts")
            return await LayoutStudy.RunAsync(spec, source, numbered, byOrdinal, columns);
        if (command is "v1-stages" or "v1-ordinals" or "v1-compact")
        {
            var layout = command switch
            {
                "v1-ordinals" => GroupLayout.Frame32,
                "v1-compact" => GroupLayout.Frame16,
                _ => GroupLayout.Positions
            };
            return await StageStudy.RunAsync(name, spec, source, numbered, byOrdinal, columns, layout);
        }
        if (command == "v1-fanout")
            return await FanoutStudy.RunAsync(name, spec, source, numbered, byOrdinal, columns);
        if (command is "v1-threshold" or "v1-gaps")
            return await ThresholdStudy.RunAsync(name, spec, source, numbered, byOrdinal, columns, command == "v1-gaps");
        if (command == "v1-batch")
            return await BatchStudy.RunAsync(name, spec, source, numbered, byOrdinal, columns);
        if (command == "v1-cache")
            return await CacheStudy.RunAsync(name, spec, source, numbered, byOrdinal, columns);
        var probes = new Dictionary<string, object>();
        foreach (var (scenario, keys) in Queries(source, numbered, spec))
            probes.Add(scenario, await new LocationProbe(columns, byOrdinal, keys, BatchPlan.Merge).MeasureAsync());

        return new
        {
            runtime = Environment.Version.ToString(), observed = V1Scale.Projection(source),
            columns.Sizes, buildMs, buildAllocated = allocated, probes
        };
    }

    private static ChunkObjectKey Flip(ChunkObjectKey key)
    {
        Span<byte> id = stackalloc byte[32];
        key.ChunkId.Value.CopyTo(id);
        id[^1] ^= 1;
        return new(key.HashSuite, new(Hash256.FromBytes(id)));
    }

    // Round-robin physical ordinals ensure high fragmentation for many-pack
    // fixtures. Point misses share 31 leading bytes with a real object.
    private static IEnumerable<(string, ChunkObjectKey[])> Queries(PackRebuild source, int[] starts, V1Scale spec)
    {
        var point = source.Locations[starts[0] + 1].Frame.Key;
        yield return ("point", [point]);
        yield return ("miss", [Flip(point)]);
        if (spec.Copies) yield return ("copy", [source.Locations[starts[0]].Frame.Key]);

        int largest = spec.Locations >= 10_000 ? 10_000 : 1000;
        foreach (int count in new[] { 1000, 10_000 })
            if (count <= largest) yield return ($"batch{count}", Batch(source, starts, spec, count));
    }

    internal static ChunkObjectKey[] Batch(PackRebuild source, int[] starts, V1Scale spec, int count,
        int flipEvery = 4)
    {
        var seen = new HashSet<ChunkObjectKey>();
        var candidates = new List<ChunkObjectKey>(count);
        for (int ordinal = 0; ordinal < spec.Locations / spec.Packs && candidates.Count < count; ++ordinal)
        {
            foreach (int start in starts)
            {
                var key = source.Locations[start + ordinal].Frame.Key;
                if (seen.Add(key)) candidates.Add(key);
                if (candidates.Count == count) break;
            }
        }
        if (candidates.Count != count) throw new InvalidDataException("Insufficient keys in window.");
        return Prepare(candidates.ToArray(), flipEvery);
    }

    internal static ChunkObjectKey[] Prepare(ChunkObjectKey[] batch, int flipEvery)
    {
        int count = batch.Length;
        Array.Sort(batch, Compare);
        if (flipEvery > 0)
            for (int i = flipEvery - 1; i < count; i += flipEvery) batch[i] = Flip(batch[i]);
        Array.Sort(batch, Compare);
        for (int i = 1; i < count; ++i)
            if (Compare(batch[i - 1], batch[i]) >= 0) throw new InvalidDataException("Duplicate query.");
        return batch;

        static int Compare(ChunkObjectKey a, ChunkObjectKey b) =>
            LocationColumns.Compare(a.ChunkId.Value, b.ChunkId.Value);
    }
}
