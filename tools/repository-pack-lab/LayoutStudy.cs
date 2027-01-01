using System.Diagnostics;
using System.Security.Cryptography;
using ChunkShift.Repository.Packs;
using static System.Buffers.Binary.BinaryPrimitives;

namespace ChunkShift.Repository.PackLab;

// REPO-INDEX-005, runs 010–011. In 010 the object numbers, requested keys and hit
// masks are independent of the partition. Only physical addresses change.
internal static class LayoutStudy
{
    private static readonly string[] Modes = ["direct", "fused", "frame32", "frame16"];
    private static readonly int[][] Orders =
    [
        [0, 1, 3, 2], [1, 2, 0, 3], [2, 3, 1, 0], [3, 0, 2, 1],
        [1, 2, 0, 3], [2, 3, 1, 0], [3, 0, 2, 1], [0, 1, 3, 2]
    ];

    internal static async Task<object> RunAsync(V1Scale spec, PackRebuild source, int[] starts, string[] paths,
        LocationColumns columns)
    {
        bool replay = spec == V1Scale.Profile("ceiling");
        if (!replay && (spec.Locations != 131_072 || columns.Copies != 0 || spec.Locations % spec.Packs != 0))
            throw new InvalidDataException("Expected equal partitions or the original 1M corpus.");
        int checks = BatchChecks.Validate(BatchPlan.Gap32);
        foreach (var layout in new[] { GroupLayout.Positions, GroupLayout.Frame32, GroupLayout.Frame16 })
            await BatchChecks.ValidateGroupingAsync(source, columns, paths, layout);
        await BatchChecks.ValidateCompactAsync(source, columns, paths, spec, starts);

        var cases = new Dictionary<string, object>();
        if (replay)
        {
            // Recover the exact two regressions and the repeated stripes win,
            // including the untouched rows of the original 1M segment.
            foreach (var (count, start, end, origin) in FanoutStudy.Windows)
            {
                var requests = StageStudy.Requests(source, spec, starts, count, start, end, origin);
                foreach (var work in requests)
                    if ((count, work.Name) is (32_000, "p512" or "stripes") or (48_000, "p64"))
                        cases.Add(work.Name, await CompareAsync(columns, paths, work.Keys, work.Packs, false));
            }
        }
        else
        {
            foreach (var label in new[] { "spread32", "stripes32", "spread48" })
            {
                var keys = Select(source, spec, starts, label);
                bool partial = (spec.Packs, label) is (512, "spread32") or (1024, "stripes32") or (64, "spread48");
                cases.Add(label, await CompareAsync(columns, paths, keys, spec.Packs, partial));
            }
        }
        return new
        {
            runtime = Environment.Version.ToString(), observed = V1Scale.Projection(source),
            columns.Sizes, checks, frequency = Stopwatch.Frequency, modes = Modes, orders = Orders, cases
        };
    }

    private static ChunkObjectKey[] Select(PackRebuild source, V1Scale spec, int[] starts, string label)
    {
        int count = label == "spread48" ? 48_000 : 32_000;
        int origin = count == 32_000 ? 137 : 701;
        int width = spec.Locations / spec.Packs;
        var keys = new ChunkObjectKey[count];
        Span<byte> id = stackalloc byte[32];
        int n = 0;
        for (int i = 0; i < spec.Locations && n < count; ++i)
        {
            int number = (origin + 405 * i) % spec.Locations;
            var key = source.Locations[starts[number / width] + number % width].Frame.Key;
            if (label == "stripes32")
            {
                key.ChunkId.Value.CopyTo(id);
                if (id[0] % 8 is not (3 or 4)) continue;
            }
            keys[n++] = key;
        }
        if (n != count) throw new InvalidDataException("Insufficient candidate keys.");
        return V1Locations.Prepare(keys, 4);
    }

    private static async Task<object> CompareAsync(LocationColumns columns, string[] paths,
        ChunkObjectKey[] keys, int touched, bool partial)
    {
        var probes = new LocationProbe[Modes.Length];
        var memory = new Dictionary<string, object>();
        for (int i = 0; i < probes.Length; ++i)
        {
            var layout = i switch { 2 => GroupLayout.Frame32, 3 => GroupLayout.Frame16, _ => GroupLayout.Positions };
            long before = GC.GetAllocatedBytesForCurrentThread();
            var probe = new LocationProbe(columns, paths, keys, BatchPlan.Gap32, layout);
            long allocated = GC.GetAllocatedBytesForCurrentThread() - before;
            if (probe.Compact != (i == 3)) throw new InvalidDataException("Unexpected fallback.");
            probes[i] = probe;
            memory.Add(Modes[i], probe.Workspace(allocated));
        }

        probes[0].Direct();
        var answer = probes[0].Project();
        if (answer.Packs != touched || answer.Hits != keys.Length * 3 / 4 || answer.Locations != answer.Hits)
            throw new InvalidDataException("Unexpected batch footprint.");
        int[] ends = new int[paths.Length];
        var projection = Project(keys, columns, probes[0].Matches, answer, ends);
        var traces = new Dictionary<string, object>();
        var packs = Enumerable.Range(0, paths.Length);
        int[] warmOrder = packs.OrderBy(p => ends[p] > (p == 0 ? 0 : ends[p - 1])).ToArray();
        using (var warm = new Trace("warm", columns, paths, columns.Table.Sum(BoundedIndexCache.Charge), warmOrder))
        {
            await warm.PrimeAsync();
            for (int block = -1; block < Orders.Length; ++block)
                await warm.BlockAsync(block, probes, answer, ends);
            traces.Add("warm", warm.Export());
        }

        if (partial)
        {
            using var lru = new Trace("lru", columns, paths, answer.CacheBytes / 2);
            using var resident = new Trace("resident", columns, paths, answer.CacheBytes / 2);
            await lru.PrimeAsync();
            await resident.PrimeAsync();
            for (int block = -1; block < Orders.Length; ++block)
            {
                // Both policies persist between calls. Balance which one
                // runs first within each starting half of the resident trace.
                bool lruFirst = block < 0 || block % 4 < 2;
                await (lruFirst ? lru : resident).BlockAsync(block, probes, answer, ends);
                await (lruFirst ? resident : lru).BlockAsync(block, probes, answer, ends);
            }
            traces.Add("lru", lru.Export());
            traces.Add("resident", resident.Export());
        }
        return new { projection, memory, traces };
    }

    private static object Project(ChunkObjectKey[] keys, LocationColumns columns,
        ReadOnlySpan<LocationColumns.Match> matches, LocationProbe.Answer answer, int[] ends)
    {
        using var queries = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        using var logical = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        Span<byte> row = stackalloc byte[33];
        int at = 0;
        for (int q = 0; q < keys.Length; ++q)
        {
            keys[q].ChunkId.Value.CopyTo(row);
            queries.AppendData(row[..32]);
            bool hit = at < matches.Length && matches[at].Query == q;
            row[32] = hit ? (byte)1 : (byte)0;
            logical.AppendData(row);
            if (hit) ++ends[columns.Pack(matches[at++].Row)];
        }
        if (at != matches.Length) throw new InvalidDataException("Expected one match per hit.");
        int minRows = ends.Where(value => value > 0).Min(), maxRows = ends.Max();
        var counts = new byte[ends.Length * sizeof(int)];
        for (int p = 0; p < ends.Length; ++p)
        {
            WriteInt32LittleEndian(counts.AsSpan(p * sizeof(int)), ends[p]);
            if (p > 0) ends[p] += ends[p - 1];
        }
        return new
        {
            answer, minRows, maxRows,
            countsSha256 = Convert.ToHexStringLower(SHA256.HashData(counts)),
            querySha256 = Convert.ToHexStringLower(queries.GetHashAndReset()),
            logicalSha256 = Convert.ToHexStringLower(logical.GetHashAndReset())
        };
    }

    private sealed class Trace(string policy, LocationColumns columns, string[] paths, long budget,
        int[]? warmOrder = null) : IDisposable
    {
        // Each indirect resolver has its own persistent cache. A touches none.
        private readonly BoundedIndexCache[] _caches = Enumerable.Range(1, Modes.Length - 1)
            .Select(_ => new BoundedIndexCache(columns.Table, paths, budget)).ToArray();
        private readonly int[] _pending = policy == "resident" ? new int[paths.Length] : [];
        private readonly int _capacity = policy == "warm" ? paths.Length : paths.Length / 2;
        private readonly List<object> _samples = new((Orders.Length + 1) * Modes.Length);

        internal async Task PrimeAsync()
        {
            foreach (var cache in _caches)
            {
                for (int p = 0; p < _capacity; ++p) await cache.VisitAsync(p, static _ => { });
                var state = cache.Snapshot();
                if (state.Opens != _capacity || state.Resident != budget || state.Evictions != 0 ||
                    state.Bypasses != 0 || state.OldestFirst != Range(0))
                    throw new InvalidDataException("Incomplete cache priming.");
            }
        }

        private string Range(int first) => string.Join(',', Enumerable.Range(first, _capacity));

        internal async Task BlockAsync(int block, LocationProbe[] probes, LocationProbe.Answer answer, int[] ends)
        {
            foreach (int side in Orders[Math.Max(block, 0)])
            {
                var probe = probes[side];
                var cache = side == 0 ? null : _caches[side - 1];
                var timing = await MeasureAsync(probe, cache, policy == "warm", _pending);
                if (probe.Project() != answer || cache != null && !probe.GroupEnds.SequenceEqual(ends))
                    throw new InvalidDataException("Physical answer or group changed.");
                object? state = null;
                if (cache != null)
                {
                    var s = cache.Snapshot();
                    // A warm subset moves to the back in ascending PackOrdinal
                    // order. Half-budget traces always visit every pack.
                    int oldest = warmOrder?[0] ?? (policy == "resident" && block % 2 == 0 ? 0 : _capacity);
                    string order = warmOrder == null ? Range(oldest) : string.Join(',', warmOrder);
                    if (s.OldestFirst != order) throw new InvalidDataException("LRU order changed.");
                    state = new
                    {
                        s.Hits, s.Opens, s.Evictions, s.Bypasses, s.IndexBytes, s.Resident,
                        s.Peak, s.LivePeak, s.PeakSources, oldest
                    };
                }
                _samples.Add(new { block, mode = Modes[side], timing, state });
            }
        }

        internal object Export() => new { budget, pendingBytes = _pending.Length * sizeof(int), samples = _samples };

        public void Dispose()
        {
            foreach (var cache in _caches) cache.Dispose();
        }
    }

    private static async ValueTask<object> MeasureAsync(LocationProbe probe, BoundedIndexCache? cache,
        bool warm, int[] pending)
    {
        probe.Reset();
        int thread = Environment.CurrentManagedThreadId;
        long process = GC.GetTotalAllocatedBytes(precise: true);
        long before = GC.GetAllocatedBytesForCurrentThread();
        long start = Stopwatch.GetTimestamp();
        probe.Search();
        long found = Stopwatch.GetTimestamp();
        long grouped = found;
        if (cache == null) probe.DirectMatches();
        else
        {
            if (probe.Group()) throw new InvalidDataException("Expected dense counting sort.");
            grouped = Stopwatch.GetTimestamp();
            await probe.ResolveGroupsAsync(cache, pending.Length != 0, pending, false);
        }
        long finish = Stopwatch.GetTimestamp();
        long? allocated = null;
        if (warm || cache == null)
        {
            allocated = GC.GetAllocatedBytesForCurrentThread() - before;
            if (thread != Environment.CurrentManagedThreadId || allocated < 0)
                throw new InvalidDataException("Synchronous sample crossed threads.");
        }
        long processAllocated = GC.GetTotalAllocatedBytes(precise: true) - process;
        return new
        {
            total = finish - start, search = found - start, group = grouped - found, resolve = finish - grouped,
            allocated, processAllocated
        };
    }
}
