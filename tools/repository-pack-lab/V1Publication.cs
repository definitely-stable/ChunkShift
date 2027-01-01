using System.Diagnostics;
using System.Globalization;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.PackLab;

// REPO-PUBLISH-001. Keep the worker binary compatible with the pre-optimization assembly.
internal static class V1Publication
{
    internal static async Task<object> RunAsync(string[] args)
    {
        if (args is not [_, "seed" or "run", "mixed" or "ceiling" or "combined", var source, var root] ||
            args is [_, "seed", "combined", ..])
            throw new ArgumentException("Use seed for mixed or ceiling, run for either profile or combined.");
        var limits = new RepositoryLimits
        {
            Index = new() { MaxSegmentLocations = args[2] == "mixed" ? 8000 : 250_000, MaxViewBytes = 64 << 20 }
        };
        if (args[1] == "seed")
        {
            if (Directory.Exists(root)) throw new IOException("Use a fresh seed directory.");
            var packs = await InstallAsync(source, limits.Index.Pack, V1Scale.Profile(args[2]).Packs, root);
            var store = new RepositoryStore(root, limits);
            var result = await store.PublishAsync("main", null, packs, maxAttempts: 1);
            return new { space = store.Open(result.Head).Generation.IndexSpace.ToHexLower() };
        }

        string warm = root + "-warm";
        if (!Directory.Exists(root) || Directory.Exists(warm)) throw new IOException("Expected an isolated trial.");
        await SeriesAsync(warm, limits, await InstallAsync(source, limits.Index.Pack, 3, warm), 0);
        var additions = await InstallAsync(source, limits.Index.Pack, 3, root);
        GC.Collect();
        GC.WaitForPendingFinalizers();
        GC.Collect();
        return new { runtime = Environment.Version.ToString(), samples = await SeriesAsync(root, limits, additions, 1) };
    }

    internal static async Task<PackDescriptor[]> InstallAsync(string source, PackLimits limits, int count, string directory)
    {
        Directory.CreateDirectory(directory);
        var descriptors = new PackDescriptor[count];
        for (int i = 0; i < count; ++i)
        {
            string path = Path.Combine(source, $"{i}.pack");
            using var input = File.OpenRead(path);
            var verified = await PackVerification.VerifyForRebuildAsync(input, limits, default);
            descriptors[i] = verified.Descriptor;
            File.Copy(path, Path.Combine(directory, descriptors[i].PackId.Value.ToHexLower() + ".pack"));
        }
        return descriptors;
    }

    private static async Task<List<object>> SeriesAsync(string root, RepositoryLimits limits,
        PackDescriptor[] packs, int sequence)
    {
        long ready = 0, staged = 0, swapped = 0, synced = 0;
        var store = new RepositoryStore(root, limits, point =>
        {
            switch (point)
            {
                case PublicationPoint.PacksReady: ready = Stopwatch.GetTimestamp(); break;
                case PublicationPoint.RefStaged: staged = Stopwatch.GetTimestamp(); break;
                case PublicationPoint.RefSwapped: swapped = Stopwatch.GetTimestamp(); break;
                case PublicationPoint.RefSynced: synced = Stopwatch.GetTimestamp(); break;
            }
        });
        var head = store.Head("main");
        if ((head?.Sequence ?? 0) != sequence) throw new InvalidDataException("Unexpected starting head.");
        var samples = new List<object>();
        using var self = Process.GetCurrentProcess();
        foreach (var pack in packs)
        {
            ready = staged = swapped = synced = 0;
            var io = Io();
            long allocated = GC.GetTotalAllocatedBytes(precise: true);
            var cpu = Environment.CpuUsage.TotalTime;
            long start = Stopwatch.GetTimestamp();
            var result = await store.PublishAsync("main", head, [pack], maxAttempts: 1);
            long stop = Stopwatch.GetTimestamp();
            double cpuMs = (Environment.CpuUsage.TotalTime - cpu).TotalMilliseconds;
            allocated = GC.GetTotalAllocatedBytes(precise: true) - allocated;
            var after = Io();
            head = result.Head;
            if (!(start <= ready && ready <= staged && staged <= swapped && swapped <= synced && synced <= stop) ||
                !result.Changed || result.Rebases != 0 || result.Head.Sequence != ++sequence || head != store.Head("main"))
                throw new InvalidDataException("Publication checkpoints or named head differ.");
            self.Refresh();
            samples.Add(new
            {
                sequence, generation = result.Head.Id.Value.ToHexLower(), ms = Ms(start, stop), cpuMs, allocated,
                packsMs = Ms(start, ready), stageMs = Ms(ready, staged), admitToSwapMs = Ms(staged, swapped),
                finishMs = Ms(swapped, stop), rchar = after.Read - io.Read, wchar = after.Write - io.Write,
                rss = self.WorkingSet64, peak = self.PeakWorkingSet64
            });
        }
        return samples;
    }

    private static double Ms(long begin, long end) => Stopwatch.GetElapsedTime(begin, end).TotalMilliseconds;

    // Linux per-process logical I/O, including scratch and barriers' bookkeeping.
    internal static (long Read, long Write) Io()
    {
        string[] lines = File.ReadAllLines("/proc/self/io");
        long Field(string name) => long.Parse(lines.Single(s => s.StartsWith(name, StringComparison.Ordinal))
            .AsSpan(name.Length), CultureInfo.InvariantCulture);
        return (Field("rchar:"), Field("wchar:"));
    }
}
