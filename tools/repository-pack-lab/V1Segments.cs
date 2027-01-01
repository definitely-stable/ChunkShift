using System.Diagnostics;
using System.Globalization;
using ChunkShift.Primitives;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.PackLab;

/// <summary>REPO-INDEX-006. Each mode runs in a fresh Linux process.</summary>
internal static partial class V1Segments
{
    private sealed record Cost(double Ms, double CpuMs, long Allocated);
    private sealed class Timer
    {
        private readonly long _allocation = GC.GetTotalAllocatedBytes(precise: true);
        private readonly TimeSpan _cpu = Environment.CpuUsage.TotalTime;
        private readonly long _start = Stopwatch.GetTimestamp();

        internal Cost Stop()
        {
            double ms = Stopwatch.GetElapsedTime(_start).TotalMilliseconds;
            var cpu = Environment.CpuUsage.TotalTime - _cpu;
            return new(ms, cpu.TotalMilliseconds, GC.GetTotalAllocatedBytes(precise: true) - _allocation);
        }
    }

    private sealed record Memory(long Rss, long Peak, long Managed, long Minor, long Major)
    {
        internal static Memory Read()
        {
            string stat = File.ReadAllText("/proc/self/stat");
            string[] fields = stat[(stat.LastIndexOf(')') + 2)..].Split(' ');
            using var self = Process.GetCurrentProcess();
            return new(self.WorkingSet64, self.PeakWorkingSet64, GC.GetTotalMemory(false),
                long.Parse(fields[7], CultureInfo.InvariantCulture), long.Parse(fields[9], CultureInfo.InvariantCulture));
        }
    }

    internal static async Task<object> RunAsync(string[] args)
    {
        string path = args[^1];
        if (Directory.Exists(path) || File.Exists(path)) throw new IOException("Use a fresh output directory.");
        var start = Memory.Read();
        object result = args switch
        {
            ["index-scale", _] => Scale(path),
            ["index-copies", _] => Copies(path),
            ["index-fanout", _] => Fanout(path),
            ["index-recover", var profile, var source, _] => await RecoverAsync(path, profile, source),
            _ => throw new ArgumentException("Invalid segment study.", nameof(args))
        };
        return new { runtime = Environment.Version.ToString(), start, finish = Memory.Read(), result };
    }

    private static void Check(bool success, string reason)
    {
        if (!success) throw new InvalidDataException(reason);
    }

    private static object Inventory(IndexStore store, IndexCatalog catalog)
    {
        long keys = 0, extras = 0, packRows = 0, bytes = 0;
        foreach (var slot in catalog.Entries)
        {
            var d = slot.Segment;
            long actual = new FileInfo(store.PathOf(d.Id)).Length;
            Check(slot.Level == 1 && actual == d.Bytes, "Unexpected segment level or size.");
            keys += d.Keys;
            extras += d.Extras;
            packRows += d.Packs;
            bytes += actual;
        }
        long catalogBytes = new FileInfo(store.PathOf(catalog.Id)).Length;
        Check(catalogBytes == catalog.Bytes, "Wrong catalog size.");
        return new
        {
            catalog = catalog.Id.Value.ToHexLower(), segments = catalog.Entries.Length,
            keys, extras, packRows, bytes, catalogBytes, total = bytes + catalogBytes
        };
    }

    private static object Admission(IndexStore store, IndexCatalog catalog)
    {
        var clock = new Timer();
        var report = store.Validate(catalog);
        var cost = clock.Stop();
        Check(report.Locations == catalog.Locations && report.SegmentsOpened == catalog.Entries.Length,
            "Unexpected coverage or segment reread.");
        return new { cost, report };
    }

    private static async Task<object> RecoverAsync(string path, string name, string directory)
    {
        var spec = V1Scale.Profile(name);
        string[] paths = spec.Paths(directory);
        var policy = new IndexLimits
        {
            MaxSegmentLocations = name switch
            {
                "ceiling" => 250_000, "mixed" => 8000, "blake" => 1000,
                _ => throw new ArgumentException("Unexpected recovery profile.", nameof(name))
            },
            MaxViewBytes = 64 << 20
        };
        var store = new IndexStore(path, policy);
        var shuffled = paths.Select(p => new IndexSource(p)).ToArray();
        new Random(145).Shuffle(shuffled);
        var clock = new Timer();
        var build = await IndexRebuilder.RebuildAsync(store, shuffled);
        var rebuild = clock.Stop();
        Check(build.Packs == spec.Packs && build.Catalog.Locations == spec.Locations, "Rebuild count.");
        var catalog = store.OpenCatalog(build.Catalog.Id);
        var admission = Admission(store, catalog);
        var inventory = Inventory(store, catalog);
        object? merge = null;
        if (name == "mixed")
        {
            // Different directory to avoid reusing the reference generation's files.
            var target = new IndexStore(Path.Combine(path, "merge"), policy);
            var even = await IndexRebuilder.RebuildAsync(target,
                paths.Where((_, i) => i % 2 == 0).Select(p => new IndexSource(p)));
            var odd = await IndexRebuilder.RebuildAsync(target,
                paths.Where((_, i) => i % 2 != 0).Select(p => new IndexSource(p)));
            var parent = IndexRebuilder.AddDelta(target, even.Catalog.Id, odd.Catalog.Id);
            Check(target.TryAdvance(even.Catalog.Id) && target.TryAdvance(parent.Id), "Unable to select L0.");
            clock = new Timer();
            var compact = IndexRebuilder.Compact(target, parent.Id);
            var cost = clock.Stop();
            Check(compact.Catalog.Entries.SequenceEqual(catalog.Entries) && target.TryAdvance(compact.Catalog.Id),
                "Compaction disagrees with a clean rebuild.");
            merge = new
            {
                cost, compact.Inputs, compact.Outputs, compact.BytesRead, compact.BytesWritten,
                parent = parent.Id.Value.ToHexLower(), catalog = compact.Catalog.Id.Value.ToHexLower()
            };
        }
        return new
        {
            name, inventory, rebuild, build.Packs, build.PhysicalBytes, build.DecodedBytes,
            build.Runs, build.SpillBytesWritten, build.PeakTemporaryBytes, build.PeakRunReaders,
            admission, merge
        };
    }
}
