using System.Diagnostics;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Indexes;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.PackLab;

// REPO-PUBLISH-002. The control and candidate use the same driver and checkpoints.
internal static class V1Series
{
    internal static async Task<object> RunAsync(string[] args)
    {
        if (args is not [_, "seed" or "run" or "flush", "mixed" or "wide" or "spill", var source, var root, ..]
            || !int.TryParse(args[5], out int count) || count is < 2 or > 128 ||
            !int.TryParse(args[6], out int mib) || mib is not (0 or 8 or 16 or 32 or 64))
            throw new ArgumentException("Expected a bounded publication series.");
        var limits = new RepositoryLimits
        {
            MaxAdmissionMapBytes = mib << 20,
            Index = new() { MaxSegmentLocations = args[2] == "mixed" ? 8000 : 250_000, MaxViewBytes = 64 << 20 }
        };
        if (args[1] == "seed")
        {
            if (Directory.Exists(root)) throw new IOException("Expected an unused generation directory.");
            int size = args[2] switch { "mixed" => 128, "wide" => 2000, _ => 2200 };
            var input = await V1Publication.InstallAsync(source, limits.Index.Pack, size, root);
            var store = new RepositoryStore(root, limits);
            var result = await store.PublishAsync("main", null, input, maxAttempts: 1);
            var view = store.Open(result.Head);
            await view.VerifyAsync();
            return new
            {
                generation = result.Head.Id.Value.ToHexLower(), root = view.Root.Id.Value.ToHexLower(),
                catalog = view.Generation.Catalog.Value.ToHexLower(), space = view.Generation.IndexSpace.ToHexLower(),
                packs = view.Root.Packs.Count, locations = view.Root.Locations
            };
        }

        string warm = root + "-" + args[1] + "-warm";
        if (!Directory.Exists(root) || Directory.Exists(warm)) throw new IOException("Expected an isolated series.");
        var tiny = await V1Publication.InstallAsync(source, limits.Index.Pack, 2, warm);
        await PublishAsync(warm, limits, tiny, 0);
        if (args[1] == "flush")
        {
            await FlushAsync(warm, limits);
            return await FlushAsync(root, limits);
        }
        var packs = await V1Publication.InstallAsync(source, limits.Index.Pack, count, root);
        GC.Collect();
        GC.WaitForPendingFinalizers();
        GC.Collect();
        return new { runtime = Environment.Version.ToString(), samples = await PublishAsync(root, limits, packs, 1) };
    }

    private static async Task<object> FlushAsync(string root, RepositoryLimits limits)
    {
        var store = new RepositoryStore(root, limits);
        var head = store.Head("main")!.Value;
        var before = store.Open(head);
        var io = V1Publication.Io();
        long start = Stopwatch.GetTimestamp();
        var result = await store.CompactAsync("main", head, maxAttempts: 1);
        double ms = Stopwatch.GetElapsedTime(start).TotalMilliseconds;
        var finished = V1Publication.Io();
        var after = store.Open("main");
        if (!result.Changed || after.Generation.Head != result.Head || before.Root.Id != after.Root.Id ||
            result.Head.Sequence != head.Sequence + 1)
            throw new InvalidDataException("Final compaction lost membership or progress.");
        await after.VerifyAsync();
        return new { ms, rchar = finished.Read - io.Read, wchar = finished.Write - io.Write,
            root = after.Root.Id.Value.ToHexLower(), after.Root.Locations, result.Head.Sequence };
    }

    private static async Task<List<object>> PublishAsync(string root, RepositoryLimits limits,
        PackDescriptor[] packs, int sequence)
    {
        var metrics = new IndexReadMetrics();
        limits = limits with { Index = limits.Index with { ReadMetrics = metrics } };
        var times = new long[Enum.GetValues<PublicationPoint>().Length];
        var store = new RepositoryStore(root, limits, point =>
        {
            times[(int)point] = Stopwatch.GetTimestamp();
            if (point == PublicationPoint.CandidateOpened)
            {
                metrics.OpenTicks = metrics.ReadTicks = metrics.HashTicks = metrics.StructureTicks = 0;
                metrics.ImageBytes = metrics.ParsedBytes = 0;
            }
        });
        var head = store.Head("main");
        if ((head?.Sequence ?? 0) != sequence) throw new InvalidDataException("Unexpected seed.");
        var samples = new List<object>();
        using var self = Process.GetCurrentProcess();
        foreach (var pack in packs)
        {
            Array.Clear(times);
            var io = V1Publication.Io();
            long allocated = GC.GetTotalAllocatedBytes(precise: true);
            var cpu = Environment.CpuUsage.TotalTime;
            long start = Stopwatch.GetTimestamp();
            var result = await store.PublishAsync("main", head, [pack], maxAttempts: 1);
            long stop = Stopwatch.GetTimestamp();
            double cpuMs = (Environment.CpuUsage.TotalTime - cpu).TotalMilliseconds;
            allocated = GC.GetTotalAllocatedBytes(precise: true) - allocated;
            var after = V1Publication.Io();
            head = result.Head;
            if (!result.Changed || result.Rebases != 0 || result.Head.Sequence != ++sequence || head != store.Head("main"))
                throw new InvalidDataException("Unexpected publication result.");
            self.Refresh();
            var generation = store.Open(result.Head).Generation;
            long last = start;
            double Phase(PublicationPoint point)
            {
                long t = times[(int)point];
                if (t < last || t > stop) throw new InvalidDataException("Invalid checkpoint order.");
                double elapsed = Ms(t - last);
                last = t;
                return elapsed;
            }
            samples.Add(new
            {
                sequence, generation = generation.Head.Id.Value.ToHexLower(), root = generation.Root.Value.ToHexLower(),
                catalog = generation.Catalog.Value.ToHexLower(), ms = Ms(stop - start), cpuMs, allocated,
                packsMs = Phase(PublicationPoint.PacksReady), stageMs = Phase(PublicationPoint.IndexReady),
                rootMs = Phase(PublicationPoint.RootInstalled), genMs = Phase(PublicationPoint.GenerationInstalled),
                refMs = Phase(PublicationPoint.RefStaged), reopenMs = Phase(PublicationPoint.CandidateOpened),
                indexMs = Phase(PublicationPoint.IndexAdmitted), depsMs = Phase(PublicationPoint.DependenciesChecked),
                swapMs = Phase(PublicationPoint.RefSwapped), syncMs = Phase(PublicationPoint.RefSynced),
                finishMs = Ms(stop - last), openMs = Ms(metrics.OpenTicks),
                readMs = Ms(metrics.ReadTicks - metrics.HashTicks), hashMs = Ms(metrics.HashTicks),
                structureMs = Ms(metrics.StructureTicks), metrics.ImageBytes, metrics.ParsedBytes,
                result.InheritedLocations, rchar = after.Read - io.Read, wchar = after.Write - io.Write,
                rss = self.WorkingSet64, peak = self.PeakWorkingSet64
            });
        }
        return samples;
    }

    private static double Ms(long ticks) => ticks * 1000d / Stopwatch.Frequency;
}
