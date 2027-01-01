using System.Diagnostics;
using System.Security.Cryptography;
using ChunkShift.Primitives;
using ChunkShift.Repository.Catalogs;
using ChunkShift.Repository.Packs;

namespace ChunkShift.Repository.PackLab;

// REPO-INGEST-004. All writers stage on the empty head. Only their first
// swap is gated. Scheduling, contention retries and later CASes are real.
internal static class V1IngestContention
{
    private const int Frames = 8, Size = 4096;
    private const string Name = "main";

    internal static async Task<object> RunAsync(string[] args)
    {
        if (args is not [_, "write" or "check", var root, "1" or "2" or "4", "0" or "50" or "100"])
            throw new ArgumentException("Expected write|check directory 1|2|4 0|50|100.");
        int writers = args[3][0] - '0';
        int shared = args[4] switch { "0" => 0, "50" => Frames / 2, _ => Frames };
        int[][] rows = Enumerable.Range(0, writers).Select(writer =>
            Enumerable.Range(0, Frames).Select(i => i < shared ? i : writer * Frames + i).ToArray()).ToArray();
        int[] unique = rows.SelectMany(x => x).Distinct().Order().ToArray();
        if (args[1] == "write")
            return await WriteAsync(root, rows).ConfigureAwait(false);

        var store = new RepositoryStore(root);
        using var current = store.Open(Name);
        await CheckAsync(current, unique).ConfigureAwait(false);
        if (current.Generation.Head.Sequence != (shared == Frames ? 1 : writers) ||
            current.Root.Packs.Count != current.Generation.Head.Sequence)
            throw new InvalidDataException("Unexpected publisher or pack count.");
        var packs = Directory.GetFiles(root, "*.pack");
        long installed = packs.Sum(path => new FileInfo(path).Length);
        var rebuilt = await store.RebuildAsync(Name, current.Generation.Head).ConfigureAwait(false);
        using var after = store.Open(rebuilt.Head);
        if (after.Root.Id != current.Root.Id || !rebuilt.Changed)
            throw new InvalidDataException("Rebuild changed the root or reused the index.");
        await CheckAsync(after, unique).ConfigureAwait(false);
        if (Directory.EnumerateFiles(root, "*.tmp", SearchOption.AllDirectories).Any())
            throw new InvalidDataException("Leaked temporary state.");
        using var digest = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
        foreach (int i in unique) digest.AppendData(SHA256.HashData(Payload(i)));
        return new
        {
            visible = current.Root.Packs.Count, current.Root.Locations, retained = current.Root.PhysicalBytes,
            installed, files = packs.Length, logicalSha256 = Convert.ToHexStringLower(digest.GetHashAndReset())
        };
    }

    private static byte[] Payload(int i)
    {
        byte[] bytes = new byte[Size];
        Array.Fill(bytes, (byte)i);
        return bytes;
    }

    private static ChunkObjectKey Key(byte[] bytes) =>
        new(HashSuiteIds.Sha256V1, new ChunkId(Hash256.FromBytes(SHA256.HashData(bytes))));

    private static async Task CheckAsync(RepositoryReadView view, int[] unique)
    {
        await view.VerifyAsync().ConfigureAwait(false);
        if (view.Root.Locations != unique.Length) throw new InvalidDataException("Unexpected location count.");
        foreach (int i in unique)
        {
            byte[] data = Payload(i);
            var key = Key(data);
            if (view.Locate(key) is not [var hit] || hit.Frame.RawLength != Size ||
                !(await view.ReadAsync(key, Size).ConfigureAwait(false)).AsSpan().SequenceEqual(data))
                throw new InvalidDataException("Expected exactly one verified location per logical object.");
        }
    }

    private static async Task<object> WriteAsync(string root, int[][] rows)
    {
        PublicationFiles.CreateCollectible(root, TimeSpan.Zero);
        ThreadPool.GetMinThreads(out int workers, out int io);
        if (!ThreadPool.SetMinThreads(Math.Max(workers, rows.Length + 1), io))
            throw new InvalidOperationException("Insufficient worker budget for the staging barrier.");
        using var staged = new Barrier(rows.Length);
        int swaps = 0, copies = 0;
        using var process = Process.GetCurrentProcess();
        var cpu = process.TotalProcessorTime;
        long allocated = GC.GetTotalAllocatedBytes(precise: true);
        long start = Stopwatch.GetTimestamp();
        var attempts = await Task.WhenAll(rows.Select(row => Task.Run(async () =>
        {
            bool first = true;
            var store = new RepositoryStore(root, checkpoint: point =>
            {
                if (point == PublicationPoint.FrameCopied) Interlocked.Increment(ref copies);
                if (point != PublicationPoint.RefStaged) return;
                Interlocked.Increment(ref swaps);
                if (!first) return;
                first = false;
                if (!staged.SignalAndWait(TimeSpan.FromSeconds(30))) throw new TimeoutException("Missing writer.");
            });
            using var pin = store.BeginWriter(Name);
            using var ingest = new PackIngest(root, new());
            foreach (int i in row)
            {
                var data = Payload(i);
                await ingest.AppendAsync(data, Key(data)).ConfigureAwait(false);
            }
            var batch = await ingest.CompleteAsync().ConfigureAwait(false);
            var result = await store.PublishIngestAsync(Name, null, batch, maxAttempts: 16).ConfigureAwait(false);
            return (result, batch);
        }))).ConfigureAwait(false);
        var elapsed = Stopwatch.GetElapsedTime(start);
        allocated = GC.GetTotalAllocatedBytes(precise: true) - allocated;
        cpu = process.TotalProcessorTime - cpu;
        process.Refresh();
        long peak = process.PeakWorkingSet64;

        var restart = new RepositoryStore(root);
        var head = restart.Head(Name) ?? throw new InvalidDataException("Missing ref.");
        if (attempts.Select(x => x.batch.Packs.Single().PackId).Distinct().Count() != rows.Length)
            throw new InvalidDataException("Expected independent PackIds.");
        start = Stopwatch.GetTimestamp();
        foreach (var (_, batch) in attempts)
        {
            var replay = await restart.PublishIngestAsync(Name, head, batch).ConfigureAwait(false);
            if (replay.Changed || replay.Head != head) throw new InvalidDataException("Replay changed membership.");
        }
        var replayTime = Stopwatch.GetElapsedTime(start);
        return new
        {
            changes = attempts.Count(x => x.result.Changed), rebases = attempts.Sum(x => x.result.Rebases),
            stagedRefs = swaps, copies, incoming = attempts.Sum(x => x.batch.PhysicalBytes),
            elapsedUs = elapsed.TotalMicroseconds, cpuUs = cpu.TotalMicroseconds,
            allocated, peak, replayUs = replayTime.TotalMicroseconds
        };
    }
}
