using System.Buffers.Binary;
using System.Diagnostics;
using System.Globalization;
using ChunkShift.Primitives;
using ChunkShift.Repository.Collection;

namespace ChunkShift.Repository.PackLab;

internal static class V1GarbageMark
{
    private const int RunKeys = 1_000_000;
    private const long RssLimit = 256L << 20;

    // Exercise every mark file and merge. Keys increase within a run. Reversing the
    // run ranges forces global ordering but does not measure random-key sorting.
    internal static object Measure(string[] args)
    {
        int millions = int.Parse(args[2], CultureInfo.InvariantCulture);
        if (millions is not (1 or 10 or 100)) throw new ArgumentOutOfRangeException(nameof(args));
        if (Directory.Exists(args[1]) || File.Exists(args[1])) throw new IOException("Use a fresh directory.");
        Directory.CreateDirectory(args[1]);

        long count = (long)millions * RunKeys;
        int passes = millions switch { 1 => 1, 10 => 2, _ => 3 };
        long expectedWritten = 34 * count * passes;
        long expectedPeak = 34 * count * Math.Min(2, passes);
        using var process = Process.GetCurrentProcess();
        var started = DateTimeOffset.UtcNow;
        long allocated = GC.GetTotalAllocatedBytes(true);
        var cpu = process.TotalProcessorTime;
        var timer = Stopwatch.StartNew();
        double markSeconds, markCpuSeconds, checkSeconds, checkCpuSeconds;
        int rank = 0;
        using (var marks = LiveKeySet.Create(Input(millions), args[1], RunKeys, default))
        {
            markSeconds = timer.Elapsed.TotalSeconds;
            markCpuSeconds = (process.TotalProcessorTime - cpu).TotalSeconds;
            if (marks.Count != count || marks.BytesWritten != expectedWritten || marks.PeakTempBytes != expectedPeak)
                throw new InvalidDataException("Unexpected spill, mark count or merge volume.");

            Span<byte> data = stackalloc byte[32];
            foreach (var key in marks.Read(default))
            {
                key.ChunkId.Value.CopyTo(data);
                if (key.HashSuite != HashSuiteIds.Sha256V1 || BinaryPrimitives.ReadInt32BigEndian(data) != rank++ ||
                    data[4..].ContainsAnyExcept((byte)0))
                    throw new InvalidDataException("Incorrect GC mark.");
            }
            if (rank != count) throw new InvalidDataException("Incomplete mark stream.");
            checkSeconds = timer.Elapsed.TotalSeconds - markSeconds;
            checkCpuSeconds = (process.TotalProcessorTime - cpu).TotalSeconds - markCpuSeconds;
        }
        if (Directory.EnumerateFileSystemEntries(args[1]).Any()) throw new IOException("Leaked mark artifacts.");
        double cleanupSeconds = timer.Elapsed.TotalSeconds - checkSeconds - markSeconds;
        process.Refresh();
        long peakRss = process.PeakWorkingSet64;
        if (peakRss > RssLimit) throw new InvalidOperationException("GC mark exceeded the process memory budget.");
        return new
        {
            started, runtime = Environment.Version.ToString(), count, verified = rank,
            runKeys = RunKeys, passes, bytesWritten = expectedWritten, peakTempBytes = expectedPeak, finalBytes = 34 * count,
            allocated = GC.GetTotalAllocatedBytes(true) - allocated, peakRss, rssLimit = RssLimit,
            markSeconds, markCpuSeconds, keysPerSecond = count / markSeconds,
            checkSeconds, checkCpuSeconds, cleanupSeconds,
        };
    }

    private static IEnumerable<ChunkObjectKey> Input(int millions)
    {
        for (int run = millions - 1; run >= 0; --run)
        {
            for (int i = 0; i < RunKeys; ++i) yield return Key(run * RunKeys + i);
        }
    }

    private static ChunkObjectKey Key(int rank)
    {
        Span<byte> data = stackalloc byte[32];
        data.Clear();
        BinaryPrimitives.WriteInt32BigEndian(data, rank);
        return new(HashSuiteIds.Sha256V1, new(Hash256.FromBytes(data)));
    }
}
